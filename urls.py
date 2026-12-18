from django.urls import path

from ledger.views import endpoint
from ledger.cron_views import run_jobs


urlpatterns = [
    path(
        "api/internal/run-jobs/",
        run_jobs,
        name="run-jobs",
    ),
    path("api/<str:action>/", endpoint),
]
