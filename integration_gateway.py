"""Keep Booking's existing routes and VERA's private routes in separate WSGI apps."""
import os

def enabled():
    return os.getenv("VERA_INTEGRATION_ENABLED", "").lower() == "true"

def route_to_vera(path):
    return path in ("/health", "/app", "/app/v3") or path.startswith(("/api/", "/assets/"))

def dispatcher(booking_wsgi, vera_wsgi):
    def dispatch(environ, start_response):
        target = vera_wsgi if route_to_vera(environ.get("PATH_INFO", "")) else booking_wsgi
        return target(environ, start_response)
    return dispatch

def attach_vera(booking_app):
    from vera_app import app as vera_app
    from integration_robot import install_robot
    install_robot(vera_app)
    booking_app.wsgi_app = dispatcher(booking_app.wsgi_app, vera_app.wsgi_app)
