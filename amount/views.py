from datetime import date, datetime, timedelta
from decimal import Decimal
import smtplib

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, transaction
from django.db.models import Count, Sum
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from .models import Expense, MonthlyBudget, PasswordResetOTP
from .serializers import (
    ChangePasswordSerializer,
    ExpenseSerializer,
    ForgotPasswordSerializer,
    LoginSerializer,
    MonthlyBudgetSerializer,
    ProfileUpdateSerializer,
    ResetPasswordSerializer,
    SignupSerializer,
    UserSerializer,
    VerifyOTPSerializer,
)
from .utils import generate_otp, generate_reset_token, send_password_reset_otp_email

User = get_user_model()

OTP_EXPIRY_MINUTES = 5
RESEND_COOLDOWN_SECONDS = 60
OTP_RATE_LIMIT_WINDOW_MINUTES = 15
OTP_RATE_LIMIT_MAX_REQUESTS = 5
OTP_MAX_VERIFY_ATTEMPTS = 5
RESET_TOKEN_EXPIRY_MINUTES = 10

ORDERED_CATEGORIES = [choice[0] for choice in Expense.CATEGORY_CHOICES]


def parse_month_year(request):
    """Parse and validate optional month/year query parameters, defaulting to today."""
    today = date.today()
    raw_month = request.query_params.get('month')
    raw_year = request.query_params.get('year')

    try:
        month = int(raw_month) if raw_month is not None and raw_month != '' else today.month
        year = int(raw_year) if raw_year is not None and raw_year != '' else today.year
    except (TypeError, ValueError):
        return None, None, {'detail': 'Month and year must be valid integers.'}

    if month < 1 or month > 12:
        return None, None, {'detail': 'Month must be between 1 and 12.'}
    if year < 2000 or year > 2100:
        return None, None, {'detail': 'Year must be between 2000 and 2100.'}

    return month, year, None


def compute_expense_summary(user, month, year):
    """Aggregate expense totals and category breakdown for a user's month/year."""
    monthly_expenses = Expense.objects.filter(
        user=user,
        date__year=year,
        date__month=month,
    )

    aggregates = monthly_expenses.aggregate(
        total_spending=Coalesce(Sum('amount'), Decimal('0.00')),
        total_expenses=Count('id'),
    )

    category_totals = {cat: Decimal('0.00') for cat in ORDERED_CATEGORIES}
    grouped = monthly_expenses.values('category').annotate(
        total=Coalesce(Sum('amount'), Decimal('0.00'))
    )
    for row in grouped:
        cat_name = row['category']
        if cat_name in category_totals:
            category_totals[cat_name] = row['total']

    highest_category = None
    highest_amount = Decimal('0.00')
    for cat_name in ORDERED_CATEGORIES:
        if category_totals[cat_name] > highest_amount:
            highest_amount = category_totals[cat_name]
            highest_category = cat_name

    return {
        'month': month,
        'year': year,
        'total_spending': aggregates['total_spending'],
        'total_expenses': aggregates['total_expenses'],
        'category_totals': category_totals,
        'highest_spending_category': highest_category,
    }


def compute_budget_summary(user, month, year, total_spending=None):
    """Compute budget vs spending metrics for a user's month/year."""
    if total_spending is None:
        total_spending = Expense.objects.filter(
            user=user,
            date__year=year,
            date__month=month,
        ).aggregate(total=Coalesce(Sum('amount'), Decimal('0.00')))['total']

    budget = MonthlyBudget.objects.filter(user=user, month=month, year=year).first()
    has_budget = budget is not None
    budget_amount = budget.amount if has_budget else Decimal('0.00')
    remaining_balance = budget_amount - total_spending
    budget_exceeded = has_budget and total_spending > budget_amount
    exceeded_amount = (total_spending - budget_amount) if budget_exceeded else Decimal('0.00')

    return {
        'month': month,
        'year': year,
        'has_budget': has_budget,
        'monthly_budget': budget_amount,
        'total_spending': total_spending,
        'remaining_balance': remaining_balance,
        'budget_exceeded': budget_exceeded,
        'exceeded_amount': exceeded_amount,
    }


class SignupView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = SignupSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        user = serializer.save()
        return Response(
            {
                'message': 'Account created successfully.',
                'user': UserSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        user = serializer.validated_data['user']
        refresh = RefreshToken.for_user(user)
        return Response(
            {
                'message': 'Login successful.',
                'access': str(refresh.access_token),
                'refresh': str(refresh),
                'user': UserSerializer(user).data,
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        refresh_token = request.data.get('refresh')
        if refresh_token:
            try:
                token = RefreshToken(refresh_token)
                token.blacklist()
            except TokenError:
                return Response(
                    {'detail': 'Invalid or expired refresh token.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        return Response({'message': 'Logged out successfully.'}, status=status.HTTP_200_OK)


class ProfileView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(
            {'user': UserSerializer(request.user).data},
            status=status.HTTP_200_OK,
        )

    def put(self, request):
        serializer = ProfileUpdateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        serializer.update(request.user, serializer.validated_data)
        request.user.refresh_from_db()
        return Response(
            {
                'message': 'Profile updated successfully.',
                'user': UserSerializer(request.user).data,
            },
            status=status.HTTP_200_OK,
        )

    def patch(self, request):
        return self.put(request)


class ChangePasswordView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = ChangePasswordSerializer(
            data=request.data,
            context={'request': request},
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        serializer.save()
        return Response(
            {'message': 'Password updated successfully.'},
            status=status.HTTP_200_OK,
        )

    def put(self, request):
        return self.post(request)


def _issue_and_send_otp(email):
    """Create a hashed 6-digit OTP for a registered user and email it via SMTP."""
    generic_response = {
        'message': 'If an account with that email exists, a 6-digit OTP has been sent.',
        'cooldown_seconds': RESEND_COOLDOWN_SECONDS,
    }
    user = User.objects.filter(email__iexact=email, is_active=True).first()
    if not user:
        return Response(generic_response, status=status.HTTP_200_OK)

    now = timezone.now()
    latest_otp = PasswordResetOTP.objects.filter(user=user).order_by('-created_at').first()
    if latest_otp:
        elapsed = (now - latest_otp.created_at).total_seconds()
        if elapsed < RESEND_COOLDOWN_SECONDS:
            retry_after = max(1, int(RESEND_COOLDOWN_SECONDS - elapsed))
            return Response(
                {
                    'detail': f'Please wait {retry_after} seconds before requesting another OTP.',
                    'retry_after': retry_after,
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

    window_start = now - timedelta(minutes=OTP_RATE_LIMIT_WINDOW_MINUTES)
    recent_count = PasswordResetOTP.objects.filter(
        user=user,
        created_at__gte=window_start,
    ).count()
    if recent_count >= OTP_RATE_LIMIT_MAX_REQUESTS:
        return Response(
            {
                'detail': 'Too many OTP requests. Please try again after 15 minutes.',
                'retry_after': OTP_RATE_LIMIT_WINDOW_MINUTES * 60,
            },
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    otp = generate_otp()
    try:
        with transaction.atomic():
            PasswordResetOTP.objects.filter(user=user, is_used=False).update(is_used=True)
            PasswordResetOTP.objects.create(
                user=user,
                otp_hash=make_password(otp),
                expires_at=now + timedelta(minutes=OTP_EXPIRY_MINUTES),
            )
            send_password_reset_otp_email(user.email, otp)
    except (smtplib.SMTPException, OSError):
        return Response(
            {'detail': 'Failed to send OTP email. Please check email configuration or try again later.'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    except DatabaseError:
        return Response(
            {'detail': 'A database error occurred. Please try again later.'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    return Response(generic_response, status=status.HTTP_200_OK)


class ForgotPasswordView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        return _issue_and_send_otp(serializer.validated_data['email'])


class ResendOTPView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        return _issue_and_send_otp(serializer.validated_data['email'])


class VerifyOTPView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = VerifyOTPSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        otp = serializer.validated_data['otp']

        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if not user:
            return Response(
                {'otp': 'Invalid or expired OTP.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        otp_record = PasswordResetOTP.objects.filter(user=user).order_by('-created_at').first()
        if not otp_record:
            return Response(
                {'otp': 'No active OTP found. Please request a new OTP.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if otp_record.is_used:
            return Response(
                {'otp': 'This OTP has already been used. Please request a new one.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        now = timezone.now()
        if otp_record.expires_at <= now:
            otp_record.is_used = True
            otp_record.save(update_fields=['is_used'])
            return Response(
                {'otp': 'OTP has expired. Please request a new one.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if otp_record.attempts >= OTP_MAX_VERIFY_ATTEMPTS:
            otp_record.is_used = True
            otp_record.save(update_fields=['is_used'])
            return Response(
                {'otp': 'Maximum verification attempts exceeded. Please request a new OTP.'},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        if not check_password(otp, otp_record.otp_hash):
            otp_record.attempts += 1
            fields_to_update = ['attempts']
            if otp_record.attempts >= OTP_MAX_VERIFY_ATTEMPTS:
                otp_record.is_used = True
                fields_to_update.append('is_used')
            otp_record.save(update_fields=fields_to_update)

            remaining = max(0, OTP_MAX_VERIFY_ATTEMPTS - otp_record.attempts)
            if remaining == 0:
                return Response(
                    {'otp': 'Maximum verification attempts exceeded. Please request a new OTP.'},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            return Response(
                {'otp': f'Incorrect OTP. {remaining} attempt(s) remaining.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        reset_token = generate_reset_token()
        otp_record.is_verified = True
        otp_record.reset_token_hash = make_password(reset_token)
        otp_record.reset_token_expires_at = now + timedelta(minutes=RESET_TOKEN_EXPIRY_MINUTES)
        otp_record.save(update_fields=['is_verified', 'reset_token_hash', 'reset_token_expires_at'])

        return Response(
            {
                'message': 'OTP verified successfully.',
                'reset_token': reset_token,
            },
            status=status.HTTP_200_OK,
        )


class ResetPasswordView(APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        email = serializer.validated_data['email']
        reset_token = serializer.validated_data['reset_token']
        new_password = serializer.validated_data['new_password']

        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if not user:
            return Response(
                {'detail': 'Invalid or expired password reset session.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        otp_record = (
            PasswordResetOTP.objects.filter(user=user, is_verified=True, is_used=False)
            .order_by('-created_at')
            .first()
        )
        now = timezone.now()
        if (
            not otp_record
            or not otp_record.reset_token_hash
            or not otp_record.reset_token_expires_at
            or otp_record.reset_token_expires_at <= now
            or not check_password(reset_token, otp_record.reset_token_hash)
        ):
            return Response(
                {'detail': 'Invalid or expired password reset authorization. Please verify OTP again.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as exc:
            return Response(
                {'new_password': list(exc.messages)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            with transaction.atomic():
                user.set_password(new_password)
                user.save(update_fields=['password'])
                PasswordResetOTP.objects.filter(user=user, is_used=False).update(
                    is_used=True,
                    reset_token_hash='',
                )
        except DatabaseError:
            return Response(
                {'detail': 'Failed to update password. Please try again.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            {'message': 'Password reset successful. You can now log in with your new password.'},
            status=status.HTTP_200_OK,
        )


class ExpenseListCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        queryset = Expense.objects.filter(user=request.user)

        category = request.query_params.get('category')
        if category:
            valid_categories = {c.lower(): c for c in ORDERED_CATEGORIES}
            normalized_cat = valid_categories.get(category.strip().lower())
            if not normalized_cat:
                return Response(
                    {'category': f"Invalid category '{category}'."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            queryset = queryset.filter(category=normalized_cat)

        search = request.query_params.get('search')
        if search:
            queryset = queryset.filter(title__icontains=search.strip())

        start_date_str = request.query_params.get('start_date')
        end_date_str = request.query_params.get('end_date')
        start_date = None
        end_date = None

        if start_date_str:
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {'start_date': 'Invalid start_date format. Use YYYY-MM-DD.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        if end_date_str:
            try:
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {'end_date': 'Invalid end_date format. Use YYYY-MM-DD.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        if start_date and end_date and start_date > end_date:
            return Response(
                {'detail': 'start_date cannot be after end_date.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if start_date:
            queryset = queryset.filter(date__gte=start_date)
        if end_date:
            queryset = queryset.filter(date__lte=end_date)

        ordering = request.query_params.get('ordering', '-date')
        allowed_orderings = {'date', '-date', 'amount', '-amount', 'created_at', '-created_at'}
        if ordering not in allowed_orderings:
            return Response(
                {'ordering': f"Invalid ordering field '{ordering}'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        secondary = '-created_at' if ordering.startswith('-') else 'created_at'
        if ordering in ('date', '-date'):
            queryset = queryset.order_by(ordering, secondary)
        else:
            queryset = queryset.order_by(ordering)

        serializer = ExpenseSerializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = ExpenseSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        expense = serializer.save(user=request.user)
        return Response(
            {
                'message': 'Expense added successfully.',
                'expense': ExpenseSerializer(expense).data,
            },
            status=status.HTTP_201_CREATED,
        )


class ExpenseDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def _get_user_expense(self, request, pk):
        return get_object_or_404(Expense, pk=pk, user=request.user)

    def get(self, request, pk):
        expense = self._get_user_expense(request, pk)
        return Response(ExpenseSerializer(expense).data, status=status.HTTP_200_OK)

    def put(self, request, pk):
        expense = self._get_user_expense(request, pk)
        serializer = ExpenseSerializer(expense, data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        updated = serializer.save()
        return Response(
            {
                'message': 'Expense updated successfully.',
                'expense': ExpenseSerializer(updated).data,
            },
            status=status.HTTP_200_OK,
        )

    def patch(self, request, pk):
        expense = self._get_user_expense(request, pk)
        serializer = ExpenseSerializer(expense, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        updated = serializer.save()
        return Response(
            {
                'message': 'Expense updated successfully.',
                'expense': ExpenseSerializer(updated).data,
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request, pk):
        expense = self._get_user_expense(request, pk)
        expense.delete()
        return Response(
            {'message': 'Expense deleted successfully.'},
            status=status.HTTP_200_OK,
        )


class ExpenseSummaryView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        month, year, error = parse_month_year(request)
        if error:
            return Response(error, status=status.HTTP_400_BAD_REQUEST)

        summary = compute_expense_summary(request.user, month, year)
        is_empty = summary['total_expenses'] == 0
        summary['is_empty'] = is_empty
        summary['message'] = (
            'No expenses found for this period.'
            if is_empty
            else 'Expense summary retrieved successfully.'
        )
        return Response(summary, status=status.HTTP_200_OK)


class MonthlyBudgetView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        month, year, error = parse_month_year(request)
        if error:
            return Response(error, status=status.HTTP_400_BAD_REQUEST)

        budget = MonthlyBudget.objects.filter(
            user=request.user, month=month, year=year
        ).first()
        if not budget:
            return Response(
                {
                    'has_budget': False,
                    'month': month,
                    'year': year,
                    'budget': None,
                    'message': 'No monthly budget set for this period.',
                },
                status=status.HTTP_200_OK,
            )

        return Response(
            {
                'has_budget': True,
                'month': month,
                'year': year,
                'budget': MonthlyBudgetSerializer(budget).data,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request):
        serializer = MonthlyBudgetSerializer(
            data=request.data, context={'request': request}
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        budget = serializer.save(user=request.user)
        return Response(
            {
                'message': 'Monthly budget created successfully.',
                'budget': MonthlyBudgetSerializer(budget).data,
            },
            status=status.HTTP_201_CREATED,
        )

    def put(self, request):
        month_raw = request.data.get('month', date.today().month)
        year_raw = request.data.get('year', date.today().year)
        try:
            month = int(month_raw)
            year = int(year_raw)
        except (TypeError, ValueError):
            return Response(
                {'detail': 'Month and year must be valid integers.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        existing = MonthlyBudget.objects.filter(
            user=request.user, month=month, year=year
        ).first()

        serializer = MonthlyBudgetSerializer(
            existing,
            data={
                'amount': request.data.get('amount'),
                'month': month,
                'year': year,
            },
            context={'request': request},
        )
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        budget = serializer.save(user=request.user)
        return Response(
            {
                'message': 'Monthly budget updated successfully.',
                'budget': MonthlyBudgetSerializer(budget).data,
            },
            status=status.HTTP_200_OK,
        )


class BudgetSummaryView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        month, year, error = parse_month_year(request)
        if error:
            return Response(error, status=status.HTTP_400_BAD_REQUEST)

        summary = compute_budget_summary(request.user, month, year)
        return Response(summary, status=status.HTTP_200_OK)


class DashboardView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        month, year, error = parse_month_year(request)
        if error:
            return Response(error, status=status.HTTP_400_BAD_REQUEST)

        expense_summary = compute_expense_summary(request.user, month, year)
        budget_summary = compute_budget_summary(
            request.user, month, year, total_spending=expense_summary['total_spending']
        )

        recent_qs = Expense.objects.filter(
            user=request.user,
            date__year=year,
            date__month=month,
        )[:5]

        return Response(
            {
                'month': month,
                'year': year,
                'has_budget': budget_summary['has_budget'],
                'total_monthly_budget': budget_summary['monthly_budget'],
                'total_spending': expense_summary['total_spending'],
                'remaining_balance': budget_summary['remaining_balance'],
                'total_expenses': expense_summary['total_expenses'],
                'category_spending': expense_summary['category_totals'],
                'highest_spending_category': expense_summary['highest_spending_category'],
                'budget_exceeded': budget_summary['budget_exceeded'],
                'budget_exceeded_amount': budget_summary['exceeded_amount'],
                'recent_expenses': ExpenseSerializer(recent_qs, many=True).data,
            },
            status=status.HTTP_200_OK,
        )
