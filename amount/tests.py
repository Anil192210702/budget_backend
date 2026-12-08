from datetime import timedelta
from decimal import Decimal
import re
from django.core import mail
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import Expense, MonthlyBudget, PasswordResetOTP

User = get_user_model()


class ExpenseTrackerAPITests(APITestCase):
    def setUp(self):
        self.signup_url = reverse('auth-signup')
        self.login_url = reverse('auth-login')
        self.refresh_url = reverse('auth-token-refresh')
        self.logout_url = reverse('auth-logout')
        self.expenses_url = reverse('expense-list-create')
        self.expense_summary_url = reverse('expense-summary')
        self.budget_url = reverse('monthly-budget')
        self.budget_summary_url = reverse('budget-summary')
        self.dashboard_url = reverse('dashboard')

        self.user1_data = {
            'username': 'aarav',
            'email': 'aarav@college.edu',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
        }
        self.user2_data = {
            'username': 'priya',
            'email': 'priya@college.edu',
            'password': 'StrongPassword456!',
            'confirm_password': 'StrongPassword456!',
        }

    def _signup_and_login(self, user_data):
        res_signup = self.client.post(self.signup_url, user_data, format='json')
        self.assertEqual(res_signup.status_code, status.HTTP_201_CREATED)

        res_login = self.client.post(
            self.login_url,
            {'username': user_data['username'], 'password': user_data['password']},
            format='json',
        )
        self.assertEqual(res_login.status_code, status.HTTP_200_OK)
        return res_login.data['access'], res_login.data['refresh']

    def test_auth_signup_login_email_and_invalid_password(self):
        # Mismatched password
        bad_signup = {**self.user1_data, 'confirm_password': 'MismatchPassword1!'}
        res = self.client.post(self.signup_url, bad_signup, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        # Successful signup
        access, refresh = self._signup_and_login(self.user1_data)
        self.assertTrue(access)
        self.assertTrue(refresh)

        # Login with email
        res_email = self.client.post(
            self.login_url,
            {'username': self.user1_data['email'], 'password': self.user1_data['password']},
            format='json',
        )
        self.assertEqual(res_email.status_code, status.HTTP_200_OK)
        self.assertIn('access', res_email.data)

        # Invalid password
        res_bad = self.client.post(
            self.login_url,
            {'username': self.user1_data['username'], 'password': 'WrongPassword'},
            format='json',
        )
        self.assertEqual(res_bad.status_code, status.HTTP_400_BAD_REQUEST)

        # Token refresh
        res_refresh = self.client.post(
            self.refresh_url, {'refresh': refresh}, format='json'
        )
        self.assertEqual(res_refresh.status_code, status.HTTP_200_OK)
        self.assertIn('access', res_refresh.data)

        # Logout
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {res_refresh.data["access"]}')
        res_logout = self.client.post(
            self.logout_url, {'refresh': res_refresh.data['refresh']}, format='json'
        )
        self.assertEqual(res_logout.status_code, status.HTTP_200_OK)

    def test_unauthorized_access_blocked(self):
        self.assertEqual(
            self.client.get(self.expenses_url).status_code, status.HTTP_401_UNAUTHORIZED
        )
        self.assertEqual(
            self.client.get(self.budget_url).status_code, status.HTTP_401_UNAUTHORIZED
        )
        self.assertEqual(
            self.client.get(self.dashboard_url).status_code, status.HTTP_401_UNAUTHORIZED
        )

    def test_expense_crud_validation_filtering_and_isolation(self):
        access1, _ = self._signup_and_login(self.user1_data)
        access2, _ = self._signup_and_login(self.user2_data)

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access1}')

        # Empty expense list & summary
        res_empty = self.client.get(f'{self.expense_summary_url}?month=12&year=2026')
        self.assertEqual(res_empty.status_code, status.HTTP_200_OK)
        self.assertTrue(res_empty.data['is_empty'])
        self.assertEqual(res_empty.data['total_expenses'], 0)
        self.assertIsNone(res_empty.data['highest_spending_category'])

        # Invalid title (spaces only) & invalid amount (<= 0)
        res_bad_title = self.client.post(
            self.expenses_url,
            {'title': '   ', 'amount': '100.00', 'category': 'Food', 'date': '2026-12-01'},
            format='json',
        )
        self.assertEqual(res_bad_title.status_code, status.HTTP_400_BAD_REQUEST)

        res_bad_amt = self.client.post(
            self.expenses_url,
            {'title': 'Lunch', 'amount': '0', 'category': 'Food', 'date': '2026-12-01'},
            format='json',
        )
        self.assertEqual(res_bad_amt.status_code, status.HTTP_400_BAD_REQUEST)

        # Create expense
        res_add = self.client.post(
            self.expenses_url,
            {
                'title': 'Lunch',
                'amount': '250.00',
                'category': 'Food',
                'date': '2026-12-05',
                'description': 'Cafeteria',
            },
            format='json',
        )
        self.assertEqual(res_add.status_code, status.HTTP_201_CREATED)
        exp_id = res_add.data['expense']['id']

        # Duplicate genuine expense allowed
        res_dup = self.client.post(
            self.expenses_url,
            {
                'title': 'Lunch',
                'amount': '250.00',
                'category': 'Food',
                'date': '2026-12-05',
                'description': 'Cafeteria',
            },
            format='json',
        )
        self.assertEqual(res_dup.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Expense.objects.count(), 2)

        # Another user cannot access user1's expense
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access2}')
        res_other = self.client.get(reverse('expense-detail', args=[exp_id]))
        self.assertEqual(res_other.status_code, status.HTTP_404_NOT_FOUND)

        # Back to user1: invalid date range rejected
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access1}')
        res_bad_range = self.client.get(
            f'{self.expenses_url}?start_date=2026-12-10&end_date=2026-12-01'
        )
        self.assertEqual(res_bad_range.status_code, status.HTTP_400_BAD_REQUEST)

        # Combined filters
        res_filtered = self.client.get(
            f'{self.expenses_url}?category=Food&search=Lun&start_date=2026-12-01&end_date=2026-12-31&ordering=-date'
        )
        self.assertEqual(res_filtered.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_filtered.data), 2)

    def test_assignment_scenarios_budget_and_dashboard(self):
        access, _ = self._signup_and_login(self.user1_data)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')

        # Create monthly budget 5000 for 12/2026
        res_budget = self.client.post(
            self.budget_url,
            {'amount': '5000.00', 'month': 12, 'year': 2026},
            format='json',
        )
        self.assertEqual(res_budget.status_code, status.HTTP_201_CREATED)

        # Duplicate POST for same month/year rejected
        res_budget_dup = self.client.post(
            self.budget_url,
            {'amount': '6000.00', 'month': 12, 'year': 2026},
            format='json',
        )
        self.assertEqual(res_budget_dup.status_code, status.HTTP_400_BAD_REQUEST)

        # Add 5 sample expenses
        samples = [
            ('Lunch', '250.00', 'Food', '2026-12-05'),
            ('Bus Pass', '800.00', 'Travel', '2026-12-04'),
            ('Movie', '350.00', 'Entertainment', '2026-12-03'),
            ('Groceries', '1200.00', 'Food', '2026-12-02'),
            ('Internet', '700.00', 'Bills', '2026-12-01'),
        ]
        created_ids = {}
        for title, amount, category, exp_date in samples:
            r = self.client.post(
                self.expenses_url,
                {'title': title, 'amount': amount, 'category': category, 'date': exp_date},
                format='json',
            )
            self.assertEqual(r.status_code, status.HTTP_201_CREATED)
            created_ids[title] = r.data['expense']['id']

        # Expected Initial Results
        dash = self.client.get(f'{self.dashboard_url}?month=12&year=2026').data
        self.assertEqual(Decimal(str(dash['total_spending'])), Decimal('3300.00'))
        self.assertEqual(dash['total_expenses'], 5)
        self.assertEqual(Decimal(str(dash['remaining_balance'])), Decimal('1700.00'))
        self.assertEqual(Decimal(str(dash['category_spending']['Food'])), Decimal('1450.00'))
        self.assertEqual(Decimal(str(dash['category_spending']['Travel'])), Decimal('800.00'))
        self.assertEqual(
            Decimal(str(dash['category_spending']['Entertainment'])), Decimal('350.00')
        )
        self.assertEqual(Decimal(str(dash['category_spending']['Bills'])), Decimal('700.00'))
        self.assertEqual(Decimal(str(dash['category_spending']['Shopping'])), Decimal('0.00'))
        self.assertEqual(Decimal(str(dash['category_spending']['Others'])), Decimal('0.00'))
        self.assertEqual(dash['highest_spending_category'], 'Food')
        self.assertFalse(dash['budget_exceeded'])

        # Scenario 1 - Edit Lunch from 250 to 300
        self.client.put(
            reverse('expense-detail', args=[created_ids['Lunch']]),
            {'title': 'Lunch', 'amount': '300.00', 'category': 'Food', 'date': '2026-12-05'},
            format='json',
        )
        dash1 = self.client.get(f'{self.dashboard_url}?month=12&year=2026').data
        self.assertEqual(Decimal(str(dash1['total_spending'])), Decimal('3350.00'))
        self.assertEqual(dash1['total_expenses'], 5)
        self.assertEqual(Decimal(str(dash1['remaining_balance'])), Decimal('1650.00'))
        self.assertEqual(Decimal(str(dash1['category_spending']['Food'])), Decimal('1500.00'))

        # Scenario 2 - Delete Movie
        self.client.delete(reverse('expense-detail', args=[created_ids['Movie']]))
        dash2 = self.client.get(f'{self.dashboard_url}?month=12&year=2026').data
        self.assertEqual(Decimal(str(dash2['total_spending'])), Decimal('3000.00'))
        self.assertEqual(dash2['total_expenses'], 4)
        self.assertEqual(Decimal(str(dash2['remaining_balance'])), Decimal('2000.00'))
        self.assertEqual(
            Decimal(str(dash2['category_spending']['Entertainment'])), Decimal('0.00')
        )

        # Scenario 3 - Add 3000 expense -> exceeded by 1000
        self.client.post(
            self.expenses_url,
            {
                'title': 'Hostel Fee',
                'amount': '3000.00',
                'category': 'Others',
                'date': '2026-12-06',
            },
            format='json',
        )
        dash3 = self.client.get(f'{self.dashboard_url}?month=12&year=2026').data
        self.assertEqual(Decimal(str(dash3['total_spending'])), Decimal('6000.00'))
        self.assertEqual(dash3['total_expenses'], 5)
        self.assertEqual(Decimal(str(dash3['remaining_balance'])), Decimal('-1000.00'))
        self.assertTrue(dash3['budget_exceeded'])
        self.assertEqual(Decimal(str(dash3['budget_exceeded_amount'])), Decimal('1000.00'))

        # Updating budget updates existing record without duplicates
        res_put_budget = self.client.put(
            self.budget_url,
            {'amount': '4000.00', 'month': 12, 'year': 2026},
            format='json',
        )
        self.assertEqual(res_put_budget.status_code, status.HTTP_200_OK)
        self.assertEqual(MonthlyBudget.objects.filter(month=12, year=2026).count(), 1)
        # Existing expenses are untouched when budget is reduced
        budget_sum = self.client.get(f'{self.budget_summary_url}?month=12&year=2026').data
        self.assertEqual(Decimal(str(budget_sum['total_spending'])), Decimal('6000.00'))
        self.assertEqual(Decimal(str(budget_sum['exceeded_amount'])), Decimal('2000.00'))

    def test_signup_phone_and_profile_update_with_avatar(self):
        signup_payload = {
            **self.user1_data,
            'phone': '+91 9876543210',
            'full_name': 'Aarav Sharma',
        }
        res_signup = self.client.post(self.signup_url, signup_payload, format='json')
        self.assertEqual(res_signup.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res_signup.data['user']['phone'], '+91 9876543210')

        res_login = self.client.post(
            self.login_url,
            {'username': self.user1_data['username'], 'password': self.user1_data['password']},
            format='json',
        )
        self.assertEqual(res_login.status_code, status.HTTP_200_OK)
        self.assertEqual(res_login.data['user']['phone'], '+91 9876543210')

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {res_login.data["access"]}')
        profile_url = reverse('auth-profile')
        res_update = self.client.put(
            profile_url,
            {
                'full_name': 'Aarav K. Sharma',
                'phone': '+91 9123456789',
                'avatar': 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
            },
            format='json',
        )
        self.assertEqual(res_update.status_code, status.HTTP_200_OK)
        self.assertEqual(res_update.data['user']['full_name'], 'Aarav K. Sharma')
        self.assertEqual(res_update.data['user']['phone'], '+91 9123456789')
        self.assertTrue(res_update.data['user']['avatar'].startswith('data:image/png;base64,'))

        res_get = self.client.get(profile_url)
        self.assertEqual(res_get.status_code, status.HTTP_200_OK)
        self.assertEqual(res_get.data['user']['phone'], '+91 9123456789')

    def test_change_password(self):
        change_url = reverse('auth-change-password')

        # Unauthenticated request rejected
        res_unauth = self.client.post(
            change_url,
            {
                'current_password': self.user1_data['password'],
                'new_password': 'NewStrongPassword789!',
            },
            format='json',
        )
        self.assertEqual(res_unauth.status_code, status.HTTP_401_UNAUTHORIZED)

        self.client.post(self.signup_url, self.user1_data, format='json')
        res_login = self.client.post(
            self.login_url,
            {'username': self.user1_data['username'], 'password': self.user1_data['password']},
            format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {res_login.data["access"]}')

        # Wrong current password
        res_wrong = self.client.post(
            change_url,
            {
                'current_password': 'WrongPassword123!',
                'new_password': 'NewStrongPassword789!',
                'confirm_new_password': 'NewStrongPassword789!',
            },
            format='json',
        )
        self.assertEqual(res_wrong.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('current_password', res_wrong.data)

        # Mismatched confirm_new_password
        res_mismatch = self.client.post(
            change_url,
            {
                'current_password': self.user1_data['password'],
                'new_password': 'NewStrongPassword789!',
                'confirm_new_password': 'DifferentPassword789!',
            },
            format='json',
        )
        self.assertEqual(res_mismatch.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('confirm_new_password', res_mismatch.data)

        # Weak new password
        res_weak = self.client.post(
            change_url,
            {
                'current_password': self.user1_data['password'],
                'new_password': '123',
                'confirm_new_password': '123',
            },
            format='json',
        )
        self.assertEqual(res_weak.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('new_password', res_weak.data)

        # Valid password change
        new_password = 'NewStrongPassword789!'
        res_ok = self.client.post(
            change_url,
            {
                'current_password': self.user1_data['password'],
                'new_password': new_password,
                'confirm_new_password': new_password,
            },
            format='json',
        )
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)

        # Old password no longer works, new password works
        self.client.credentials()
        res_old_login = self.client.post(
            self.login_url,
            {'username': self.user1_data['username'], 'password': self.user1_data['password']},
            format='json',
        )
        self.assertEqual(res_old_login.status_code, status.HTTP_400_BAD_REQUEST)

        res_new_login = self.client.post(
            self.login_url,
            {'username': self.user1_data['username'], 'password': new_password},
            format='json',
        )
        self.assertEqual(res_new_login.status_code, status.HTTP_200_OK)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_forgot_password_otp_flow(self):
        forgot_url = reverse('auth-forgot-password')
        verify_url = reverse('auth-verify-otp')
        resend_url = reverse('auth-resend-otp')
        reset_url = reverse('auth-reset-password')

        # Register user1
        self.client.post(self.signup_url, self.user1_data, format='json')
        user = User.objects.get(email=self.user1_data['email'])

        # Unregistered email returns generic 200 and sends no email
        res_unknown = self.client.post(
            forgot_url, {'email': 'nobody@example.com'}, format='json'
        )
        self.assertEqual(res_unknown.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)

        # Registered email sends 6-digit OTP and does not expose OTP in response
        res_forgot = self.client.post(
            forgot_url, {'email': self.user1_data['email']}, format='json'
        )
        self.assertEqual(res_forgot.status_code, status.HTTP_200_OK)
        self.assertNotIn('otp', res_forgot.data)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, 'Password Reset OTP – Expense Tracker')

        match = re.search(r'Your OTP is:\s*(\d{6})', mail.outbox[0].body)
        self.assertIsNotNone(match)
        otp1 = match.group(1)
        self.assertNotIn(otp1, str(res_forgot.data))

        otp_record1 = PasswordResetOTP.objects.filter(user=user).first()
        self.assertIsNotNone(otp_record1)
        self.assertNotEqual(otp_record1.otp_hash, otp1)

        # Cooldown enforced on immediate resend
        res_cooldown = self.client.post(
            resend_url, {'email': self.user1_data['email']}, format='json'
        )
        self.assertEqual(res_cooldown.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

        # Simulate cooldown elapsed -> resend invalidates previous OTP and sends new OTP
        PasswordResetOTP.objects.filter(pk=otp_record1.pk).update(
            created_at=timezone.now() - timedelta(seconds=65)
        )
        res_resend = self.client.post(
            resend_url, {'email': self.user1_data['email']}, format='json'
        )
        self.assertEqual(res_resend.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 2)
        otp_record1.refresh_from_db()
        self.assertTrue(otp_record1.is_used)

        match2 = re.search(r'Your OTP is:\s*(\d{6})', mail.outbox[1].body)
        self.assertIsNotNone(match2)
        otp2 = match2.group(1)

        # Wrong OTP attempts up to 5 lock out the OTP
        wrong_otp = '000000' if otp2 != '000000' else '999999'
        for i in range(4):
            res_bad = self.client.post(
                verify_url,
                {'email': self.user1_data['email'], 'otp': wrong_otp},
                format='json',
            )
            self.assertEqual(res_bad.status_code, status.HTTP_400_BAD_REQUEST)
        res_lock = self.client.post(
            verify_url,
            {'email': self.user1_data['email'], 'otp': wrong_otp},
            format='json',
        )
        self.assertEqual(res_lock.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

        # Issue a fresh OTP (bypassing cooldown & rate-limit timestamp for test)
        otp_record2 = PasswordResetOTP.objects.filter(user=user).order_by('-created_at').first()
        PasswordResetOTP.objects.filter(pk=otp_record2.pk).update(
            created_at=timezone.now() - timedelta(seconds=65)
        )
        res_resend2 = self.client.post(
            resend_url, {'email': self.user1_data['email']}, format='json'
        )
        self.assertEqual(res_resend2.status_code, status.HTTP_200_OK)
        otp3 = re.search(r'Your OTP is:\s*(\d{6})', mail.outbox[2].body).group(1)

        # Cannot reset password without verified reset_token
        res_unverified_reset = self.client.post(
            reset_url,
            {
                'email': self.user1_data['email'],
                'reset_token': 'forged-token',
                'new_password': 'ResetPassword999!',
                'confirm_password': 'ResetPassword999!',
            },
            format='json',
        )
        self.assertEqual(res_unverified_reset.status_code, status.HTTP_400_BAD_REQUEST)

        # Verify OTP -> returns reset_token
        res_verify = self.client.post(
            verify_url,
            {'email': self.user1_data['email'], 'otp': otp3},
            format='json',
        )
        self.assertEqual(res_verify.status_code, status.HTTP_200_OK)
        reset_token = res_verify.data.get('reset_token')
        self.assertTrue(reset_token)

        # Reset password succeeds
        new_pwd = 'ResetPassword999!'
        res_reset = self.client.post(
            reset_url,
            {
                'email': self.user1_data['email'],
                'reset_token': reset_token,
                'new_password': new_pwd,
                'confirm_password': new_pwd,
            },
            format='json',
        )
        self.assertEqual(res_reset.status_code, status.HTTP_200_OK)

        # Token and OTP are single-use (replay fails)
        res_replay = self.client.post(
            reset_url,
            {
                'email': self.user1_data['email'],
                'reset_token': reset_token,
                'new_password': 'AnotherPassword999!',
                'confirm_password': 'AnotherPassword999!',
            },
            format='json',
        )
        self.assertEqual(res_replay.status_code, status.HTTP_400_BAD_REQUEST)

        # Old password fails, new password succeeds login
        res_old_login = self.client.post(
            self.login_url,
            {'username': self.user1_data['email'], 'password': self.user1_data['password']},
            format='json',
        )
        self.assertEqual(res_old_login.status_code, status.HTTP_400_BAD_REQUEST)

        res_new_login = self.client.post(
            self.login_url,
            {'username': self.user1_data['email'], 'password': new_pwd},
            format='json',
        )
        self.assertEqual(res_new_login.status_code, status.HTTP_200_OK)
