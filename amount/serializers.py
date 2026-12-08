from decimal import Decimal
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import Expense, MonthlyBudget, UserProfile

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()
    phone = serializers.SerializerMethodField()
    avatar = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'full_name', 'phone', 'avatar']

    def get_full_name(self, obj):
        profile = getattr(obj, 'profile', None)
        if profile and profile.full_name:
            return profile.full_name
        return obj.username

    def get_phone(self, obj):
        profile = getattr(obj, 'profile', None)
        return profile.phone if profile else ''

    def get_avatar(self, obj):
        profile = getattr(obj, 'profile', None)
        return profile.avatar if profile else ''


class ProfileUpdateSerializer(serializers.Serializer):
    full_name = serializers.CharField(required=True, max_length=150)
    phone = serializers.CharField(required=False, allow_blank=True, max_length=25, default='')
    avatar = serializers.CharField(required=False, allow_blank=True, default='')

    def validate_full_name(self, value):
        cleaned = (value or '').strip()
        if len(cleaned) < 2:
            raise serializers.ValidationError('Full name must be at least 2 characters.')
        return cleaned

    def validate_phone(self, value):
        return (value or '').strip()

    def update(self, instance, validated_data):
        profile, _ = UserProfile.objects.get_or_create(user=instance)
        profile.full_name = validated_data['full_name']
        if 'phone' in validated_data:
            profile.phone = validated_data['phone']
        if 'avatar' in validated_data:
            profile.avatar = validated_data['avatar']
        profile.save()
        return instance


class SignupSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(required=True)
    phone = serializers.CharField(required=False, allow_blank=True, max_length=25, default='')
    full_name = serializers.CharField(required=False, allow_blank=True, max_length=150, default='')
    password = serializers.CharField(write_only=True, required=True)
    confirm_password = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'full_name', 'phone', 'password', 'confirm_password']
        read_only_fields = ['id']

    def validate_username(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('Username cannot be empty or spaces only.')
        if User.objects.filter(username__iexact=cleaned).exists():
            raise serializers.ValidationError('A user with this username already exists.')
        return cleaned

    def validate_email(self, value):
        cleaned = value.strip().lower()
        if not cleaned:
            raise serializers.ValidationError('Email is required.')
        if User.objects.filter(email__iexact=cleaned).exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return cleaned

    def validate(self, attrs):
        password = attrs.get('password')
        confirm_password = attrs.get('confirm_password')

        if password != confirm_password:
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})

        temp_user = User(
            username=attrs.get('username', ''),
            email=attrs.get('email', ''),
        )
        try:
            validate_password(password, user=temp_user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': list(exc.messages)})

        return attrs

    def create(self, validated_data):
        validated_data.pop('confirm_password')
        phone = (validated_data.pop('phone', '') or '').strip()
        full_name = (validated_data.pop('full_name', '') or '').strip()
        user = User.objects.create_user(
            username=validated_data['username'],
            email=validated_data['email'],
            password=validated_data['password'],
        )
        UserProfile.objects.create(
            user=user,
            full_name=full_name or user.username,
            phone=phone,
        )
        return user


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(required=False, allow_blank=False)
    email = serializers.CharField(required=False, allow_blank=False)
    username_or_email = serializers.CharField(required=False, allow_blank=False)
    password = serializers.CharField(write_only=True, required=True, allow_blank=False)

    def validate(self, attrs):
        identifier = (
            attrs.get('username_or_email')
            or attrs.get('username')
            or attrs.get('email')
            or ''
        ).strip()
        password = attrs.get('password', '')

        if not identifier:
            raise serializers.ValidationError(
                {'username': 'Username or email is required.'}
            )
        if not password:
            raise serializers.ValidationError({'password': 'Password is required.'})

        user = (
            User.objects.filter(username__iexact=identifier).first()
            or User.objects.filter(email__iexact=identifier).first()
        )

        if not user or not user.check_password(password):
            raise serializers.ValidationError(
                {'detail': 'Invalid username/email or password.'}
            )

        if not user.is_active:
            raise serializers.ValidationError({'detail': 'User account is disabled.'})

        attrs['user'] = user
        return attrs


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True, required=True, allow_blank=False)
    new_password = serializers.CharField(write_only=True, required=True, allow_blank=False)
    confirm_new_password = serializers.CharField(
        write_only=True, required=False, allow_blank=True, default=''
    )

    def validate(self, attrs):
        request = self.context.get('request')
        user = getattr(request, 'user', None) or self.context.get('user')
        if not user or not user.is_authenticated:
            raise serializers.ValidationError({'detail': 'Authentication required.'})

        current_password = attrs.get('current_password', '')
        new_password = attrs.get('new_password', '')
        confirm_new_password = attrs.get('confirm_new_password', '')

        if not user.check_password(current_password):
            raise serializers.ValidationError(
                {'current_password': 'Current password is incorrect.'}
            )

        if current_password == new_password:
            raise serializers.ValidationError(
                {'new_password': 'New password must be different from your current password.'}
            )

        if confirm_new_password and new_password != confirm_new_password:
            raise serializers.ValidationError(
                {'confirm_new_password': 'New passwords do not match.'}
            )

        try:
            validate_password(new_password, user=user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'new_password': list(exc.messages)})

        return attrs

    def save(self, **kwargs):
        request = self.context.get('request')
        user = getattr(request, 'user', None) or self.context.get('user')
        user.set_password(self.validated_data['new_password'])
        user.save(update_fields=['password'])
        return user


class ExpenseSerializer(serializers.ModelSerializer):
    description = serializers.CharField(required=False, allow_blank=True, default='')

    class Meta:
        model = Expense
        fields = ['id', 'title', 'amount', 'category', 'date', 'description', 'created_at']
        read_only_fields = ['id', 'created_at']

    def validate_title(self, value):
        if value is None or not value.strip():
            raise serializers.ValidationError('Title cannot be empty or contain only spaces.')
        return value.strip()

    def validate_amount(self, value):
        if value is None or value <= Decimal('0'):
            raise serializers.ValidationError('Amount must be greater than zero.')
        return value

    def validate_category(self, value):
        valid_categories = {choice[0] for choice in Expense.CATEGORY_CHOICES}
        if value not in valid_categories:
            raise serializers.ValidationError(
                f"Invalid category. Choose from: {', '.join(c[0] for c in Expense.CATEGORY_CHOICES)}."
            )
        return value


class MonthlyBudgetSerializer(serializers.ModelSerializer):
    class Meta:
        model = MonthlyBudget
        fields = ['id', 'amount', 'month', 'year', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_amount(self, value):
        if value is None or value <= Decimal('0'):
            raise serializers.ValidationError('Budget amount must be greater than zero.')
        return value

    def validate_month(self, value):
        if value < 1 or value > 12:
            raise serializers.ValidationError('Month must be between 1 and 12.')
        return value

    def validate_year(self, value):
        if value < 2000 or value > 2100:
            raise serializers.ValidationError('Year must be between 2000 and 2100.')
        return value

    def validate(self, attrs):
        request = self.context.get('request')
        if request and request.user and self.instance is None:
            month = attrs.get('month')
            year = attrs.get('year')
            if MonthlyBudget.objects.filter(
                user=request.user, month=month, year=year
            ).exists():
                raise serializers.ValidationError(
                    {'detail': f'A budget for {month}/{year} already exists. Use PUT to update it.'}
                )
        return attrs


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField(required=True)

    def validate_email(self, value):
        return (value or '').strip().lower()


class VerifyOTPSerializer(serializers.Serializer):
    email = serializers.EmailField(required=True)
    otp = serializers.CharField(required=True, min_length=6, max_length=6)

    def validate_email(self, value):
        return (value or '').strip().lower()

    def validate_otp(self, value):
        cleaned = (value or '').strip()
        if not cleaned.isdigit() or len(cleaned) != 6:
            raise serializers.ValidationError('OTP must be a 6-digit number.')
        return cleaned


class ResetPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField(required=True)
    reset_token = serializers.CharField(required=True, allow_blank=False)
    new_password = serializers.CharField(write_only=True, required=True, allow_blank=False)
    confirm_password = serializers.CharField(write_only=True, required=True, allow_blank=False)

    def validate_email(self, value):
        return (value or '').strip().lower()

    def validate(self, attrs):
        if attrs.get('new_password') != attrs.get('confirm_password'):
            raise serializers.ValidationError({'confirm_password': 'Passwords do not match.'})
        return attrs
