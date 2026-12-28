from django.urls import include, path

urlpatterns = [path("", include("angee.graphql.urls"))]
