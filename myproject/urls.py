from django.db import connection
from django.http import JsonResponse
from django.urls import include, path


def health_check(request):
    payload = {'status': 'ok', 'service': 'Expense Tracker API'}
    if request.GET.get('check') == 'db':
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
                cursor.execute("SHOW TABLES LIKE 'auth_user'")
                has_auth_user = bool(cursor.fetchone())
            payload['db'] = 'ok' if has_auth_user else 'missing_tables'
        except Exception as exc:
            first_arg = exc.args[0] if getattr(exc, 'args', None) else None
            payload['db'] = 'error'
            payload['error_type'] = exc.__class__.__name__
            if isinstance(first_arg, int):
                payload['error_code'] = first_arg
    return JsonResponse(payload)


urlpatterns = [
    path('', health_check, name='health-check'),
    path('api/', include('amount.urls')),
]
