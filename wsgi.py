"""For hosts that run a WSGI file (PythonAnywhere and similar): `from wsgi import application`."""
import app as portal

application = portal.create_app()
portal.bootstrap_admin(application)
