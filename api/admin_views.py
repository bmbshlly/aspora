import json
from typing import cast
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.views.generic import TemplateView
from redis.exceptions import RedisError

from api.views import ITEMS_KEY, redis_client


class RedisItemForm(forms.Form):
    item_id = forms.CharField(required=False, widget=forms.HiddenInput)
    value = forms.CharField(
        label="JSON data",
        widget=forms.Textarea(attrs={"rows": 8, "cols": 80}),
        help_text='Enter a JSON object, for example: {"name": "Example"}',
    )

    def clean_value(self):
        try:
            value = json.loads(self.cleaned_data["value"])
        except json.JSONDecodeError as exc:
            raise forms.ValidationError("Enter valid JSON.") from exc
        if not isinstance(value, dict):
            raise forms.ValidationError("The Redis item must be a JSON object.")
        return value


class RedisItemsView(TemplateView):
    template_name = "admin/redis_items.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = "Redis items"
        items = kwargs.get("items")
        if items is None:
            values = cast(list[str], redis_client.hvals(ITEMS_KEY))
            items = [json.loads(value) for value in values]
        context["items"] = items
        context["form"] = kwargs.get("form", RedisItemForm())
        return context

    def get(self, request, *args, **kwargs):
        try:
            return super().get(request, *args, **kwargs)
        except RedisError:
            messages.error(request, "Redis is unavailable.")
            return self.render_to_response(self.get_context_data(items=[], redis_error=True))

    def post(self, request, *args, **kwargs):
        form = RedisItemForm(request.POST)
        if "delete_id" in request.POST:
            redis_client.hdel(ITEMS_KEY, request.POST["delete_id"])
            messages.success(request, "Redis item deleted.")
            return HttpResponseRedirect(reverse("admin-redis-items"))
        if form.is_valid():
            item_id = form.cleaned_data["item_id"] or str(uuid4())
            item = {**form.cleaned_data["value"], "id": item_id}
            redis_client.hset(ITEMS_KEY, item_id, json.dumps(item))
            messages.success(request, "Redis item saved.")
            return HttpResponseRedirect(reverse("admin-redis-items"))
        return self.render_to_response(self.get_context_data(form=form))
