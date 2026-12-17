import contextvars

correlation_id = contextvars.ContextVar("correlation_id", default="")
user_role = contextvars.ContextVar("user_role", default="")
auth_header = contextvars.ContextVar("auth_header", default="")
