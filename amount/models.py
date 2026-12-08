from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Expense(models.Model):
    CATEGORY_FOOD = 'Food'
    CATEGORY_TRAVEL = 'Travel'
    CATEGORY_SHOPPING = 'Shopping'
    CATEGORY_BILLS = 'Bills'
    CATEGORY_ENTERTAINMENT = 'Entertainment'
    CATEGORY_OTHERS = 'Others'

    CATEGORY_CHOICES = [
        (CATEGORY_FOOD, 'Food'),
        (CATEGORY_TRAVEL, 'Travel'),
        (CATEGORY_SHOPPING, 'Shopping'),
        (CATEGORY_BILLS, 'Bills'),
        (CATEGORY_ENTERTAINMENT, 'Entertainment'),
        (CATEGORY_OTHERS, 'Others'),
    ]

    id = models.AutoField(primary_key=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='expenses',
    )
    title = models.CharField(max_length=255)
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    category = models.CharField(max_length=50, choices=CATEGORY_CHOICES)
    date = models.DateField()
    description = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date', '-created_at']

    def clean(self):
        if not self.title or not self.title.strip():
            raise ValidationError({'title': 'Title cannot be empty or whitespace only.'})
        if self.amount is not None and self.amount <= Decimal('0'):
            raise ValidationError({'amount': 'Amount must be greater than zero.'})

    def save(self, *args, **kwargs):
        if self.title is not None:
            self.title = self.title.strip()
        if self.description is None:
            self.description = ''
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.title} ({self.category}) - {self.amount}'


class MonthlyBudget(models.Model):
    id = models.AutoField(primary_key=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='monthly_budgets',
    )
    amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.01'))],
    )
    month = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    year = models.PositiveIntegerField(
        validators=[MinValueValidator(2000), MaxValueValidator(2100)]
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-year', '-month']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'month', 'year'],
                name='unique_user_month_year_budget',
            )
        ]

    def clean(self):
        if self.amount is not None and self.amount <= Decimal('0'):
            raise ValidationError({'amount': 'Budget amount must be greater than zero.'})

    def __str__(self):
        return f'{self.user.username} - {self.month}/{self.year}: {self.amount}'


class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='profile',
    )
    full_name = models.CharField(max_length=150, blank=True, default='')
    phone = models.CharField(max_length=25, blank=True, default='')
    avatar = models.TextField(blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Profile({self.user.username})'


class PasswordResetOTP(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='password_reset_otps',
    )
    otp_hash = models.CharField(max_length=128)
    reset_token_hash = models.CharField(max_length=128, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    reset_token_expires_at = models.DateTimeField(null=True, blank=True)
    is_verified = models.BooleanField(default=False)
    is_used = models.BooleanField(default=False)
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'PasswordResetOTP(user={self.user_id}, verified={self.is_verified}, used={self.is_used})'
