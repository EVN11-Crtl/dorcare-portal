import app as portal

application = portal.create_app()
portal.bootstrap_admin(application)
