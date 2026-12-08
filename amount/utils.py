import secrets
from django.conf import settings
from django.core.mail import EmailMultiAlternatives


def generate_otp():
    """Generate a cryptographically secure 6-digit OTP string."""
    return f'{secrets.randbelow(1000000):06d}'


def generate_reset_token():
    """Generate a cryptographically secure URL-safe reset authorization token."""
    return secrets.token_urlsafe(32)


def send_password_reset_otp_email(recipient_email, otp):
    """Send the 6-digit password reset OTP email via configured SMTP backend."""
    subject = 'Password Reset OTP – Expense Tracker'
    text_body = (
        'Hello,\n\n'
        'We received a request to reset your Expense Tracker account password.\n'
        f'Your OTP is: {otp}\n'
        'This OTP is valid for 5 minutes.\n'
        'Please do not share this OTP with anyone.\n\n'
        'If you did not request a password reset, please ignore this email.\n\n'
        'Thank you,\n'
        'Expense Tracker Team'
    )
    html_body = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; background-color: #f8fafc; padding: 32px 16px; color: #0f172a;">
      <div style="max-width: 480px; margin: 0 auto; background-color: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; overflow: hidden;">
        <div style="background: linear-gradient(135deg, #1e40af 0%, #2563eb 100%); padding: 24px 28px; text-align: center;">
          <h1 style="margin: 0; font-size: 20px; font-weight: 700; color: #ffffff;">Expense Tracker</h1>
          <p style="margin: 6px 0 0; font-size: 13px; color: #dbeafe;">Password Reset Verification</p>
        </div>
        <div style="padding: 28px;">
          <p style="margin: 0 0 14px; font-size: 15px; line-height: 1.5;">Hello,</p>
          <p style="margin: 0 0 20px; font-size: 15px; line-height: 1.5; color: #334155;">
            We received a request to reset your Expense Tracker account password. Use the verification code below to proceed:
          </p>
          <div style="background-color: #eff6ff; border: 1px solid #bfdbfe; border-radius: 10px; padding: 18px; text-align: center; margin-bottom: 20px;">
            <span style="display: block; font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.08em; color: #1d4ed8; margin-bottom: 6px;">Your 6-Digit OTP</span>
            <span style="font-size: 32px; font-weight: 800; letter-spacing: 0.25em; color: #1e3a8a;">{otp}</span>
          </div>
          <p style="margin: 0 0 10px; font-size: 14px; color: #475569;">
            This OTP is valid for <strong>5 minutes</strong>. Please do not share this OTP with anyone.
          </p>
          <p style="margin: 0 0 20px; font-size: 14px; color: #64748b;">
            If you did not request a password reset, please ignore this email.
          </p>
          <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 20px 0;" />
          <p style="margin: 0; font-size: 13px; color: #64748b;">
            Thank you,<br />
            <strong style="color: #0f172a;">Expense Tracker Team</strong>
          </p>
        </div>
      </div>
    </div>
    """

    message = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[recipient_email],
    )
    message.attach_alternative(html_body, 'text/html')
    message.send(fail_silently=False)
