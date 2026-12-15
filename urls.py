from django.urls import path
from ledger.views import endpoint
urlpatterns=[path('api/<str:action>/',endpoint)]
