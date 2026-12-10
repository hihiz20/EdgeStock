from django.urls import path
from . import views 

# This part inside the sync_engine/urls.py file is 
# the API gateway (entry point) that lets an offline 
# warehouse scanner actually talk to your backend
# server over the internet once Wi-Fi comes back.

# So this pull/ lets the device or tablet ask
# "what has changed in the warehouse since 
# I was last online?"

# And Push/ lets the device or table say 
#"here are the changes I made while I was offline."
urlpatterns = [
    path("pull/", views.pull_updates, name="pull_updates"),
    path("push/", views.push_updates, name="push_updates"),
]

