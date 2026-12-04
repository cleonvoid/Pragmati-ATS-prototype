"""Carbon Bank's adapters: PeopleCore (core HR) and VN-PaySync payroll. tenants.py names them by this package path."""

from app.adapters.carbon_bank.peoplecore import PeopleCoreDirectory, PeopleCoreHandoff

__all__ = ["PeopleCoreDirectory", "PeopleCoreHandoff"]
