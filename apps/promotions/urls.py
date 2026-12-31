from django.urls import path
from .views import Offers,OfferDetail,OfferOptions,Preview
urlpatterns=[path("offers/",Offers.as_view()),path("offers/options/",OfferOptions.as_view()),path("offers/<str:pk>/",OfferDetail.as_view()),path("pos/offers/preview/",Preview.as_view())]
