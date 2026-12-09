"""Shared opt-in operation instrumentation without a runtime tracing dependency."""

from contextlib import nullcontext
from contextvars import ContextVar
from functools import wraps
from inspect import iscoroutinefunction, signature

observer_context = ContextVar("haulowl_observer", default=None)
AUDIT_FIELDS = {"vehicle", "vehicle_id", "incident_id", "plan_id", "proposal_id", "accepted",
                "provider_resource_id", "booking_id", "resource_id"}


def observed(name, *, kind="tool"):
    def decorate(method):
        parameters = signature(method)

        def operation(args, kwargs):
            observer = observer_context.get()
            if observer is None:
                return nullcontext()
            values = parameters.bind_partial(*args, **kwargs).arguments
            labels = {key: value for key, value in values.items()
                      if key in AUDIT_FIELDS and isinstance(value, (str, bool))}
            return observer.operation(name, kind, labels)

        if iscoroutinefunction(method):
            @wraps(method)
            async def async_wrapper(*args, **kwargs):
                with operation(args, kwargs):
                    return await method(*args, **kwargs)

            return async_wrapper

        @wraps(method)
        def sync_wrapper(*args, **kwargs):
            with operation(args, kwargs):
                return method(*args, **kwargs)

        return sync_wrapper
    return decorate
