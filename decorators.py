"""Reusable route decorators."""
from functools import wraps
from flask import flash, redirect, url_for, session

def login_required(route_function):

    @wraps(route_function)
    def wrapper(*args, **kwargs):

        if "user_id" not in session:

            flash("Please login first.")

            return redirect(
                url_for("login")
            )

        return route_function(*args, **kwargs)

    return wrapper
