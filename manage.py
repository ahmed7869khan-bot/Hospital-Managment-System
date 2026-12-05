"""Admin commands for the Hospital Management System.

  python manage.py db upgrade            create / update the database tables (run after every update)
  python manage.py backup                back up the database now
  python manage.py create-admin          create an extra admin account
  python manage.py import-masters FILE   import the filled-in master data Excel template
  python manage.py load-training-data    fictional data, ONLY for a separate training copy
"""
from flask.cli import FlaskGroup

from hms import create_app

cli = FlaskGroup(create_app=create_app)

if __name__ == "__main__":
    cli()
