from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    BudgetSummaryView,
    ChangePasswordView,
    DashboardView,
    ExpenseDetailView,
    ExpenseListCreateView,
    ExpenseSummaryView,
    ForgotPasswordView,
    LoginView,
    LogoutView,
    MonthlyBudgetView,
    ProfileView,
    ResendOTPView,
    ResetPasswordView,
    SignupView,
    VerifyOTPView,
)

urlpatterns = [
    # Authentication
    path('auth/signup/', SignupView.as_view(), name='auth-signup'),
    path('auth/login/', LoginView.as_view(), name='auth-login'),
    path('auth/token/refresh/', TokenRefreshView.as_view(), name='auth-token-refresh'),
    path('auth/logout/', LogoutView.as_view(), name='auth-logout'),
    path('auth/profile/', ProfileView.as_view(), name='auth-profile'),
    path('auth/change-password/', ChangePasswordView.as_view(), name='auth-change-password'),
    path('auth/forgot-password/', ForgotPasswordView.as_view(), name='auth-forgot-password'),
    path('auth/verify-otp/', VerifyOTPView.as_view(), name='auth-verify-otp'),
    path('auth/resend-otp/', ResendOTPView.as_view(), name='auth-resend-otp'),
    path('auth/reset-password/', ResetPasswordView.as_view(), name='auth-reset-password'),

    # Expenses
    path('expenses/', ExpenseListCreateView.as_view(), name='expense-list-create'),
    path('expenses/summary/', ExpenseSummaryView.as_view(), name='expense-summary'),
    path('expenses/<int:pk>/', ExpenseDetailView.as_view(), name='expense-detail'),

    # Monthly Budget
    path('budget/', MonthlyBudgetView.as_view(), name='monthly-budget'),
    path('budget/summary/', BudgetSummaryView.as_view(), name='budget-summary'),

    # Dashboard
    path('dashboard/', DashboardView.as_view(), name='dashboard'),
]
