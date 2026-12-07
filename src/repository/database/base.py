"""The declarative base. The worker never creates or alters tables: Flyway in hl-invest-backend
owns the schema, and the entities only describe the columns the worker touches."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
