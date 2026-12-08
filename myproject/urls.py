from django.http import JsonResponse
from django.urls import include, path


def health_check(_request):
    return JsonResponse({'status': 'ok', 'service': 'Expense Tracker API'})


urlpatterns = [
    path('', health_check, name='health-check'),
    path('api/', include('amount.urls')),
]
