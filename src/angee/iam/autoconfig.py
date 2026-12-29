SETTINGS = {
    "AUTH_USER_MODEL": "iam.User",
    "AUTHENTICATION_BACKENDS": ["angee.iam.backends.PermissionBackend"],
    "MIDDLEWARE:append": ["angee.iam.middleware.access_middleware"],
}
