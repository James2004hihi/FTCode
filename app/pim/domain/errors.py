"""Fejltyper for Product Information Management.

Når en forretningsregel brydes, kaster domænet en af disse fejl.
API'et oversætter dem til en passende HTTP-statuskode (se app/main.py).
"""


class DomainError(Exception):
    """Basisklasse for alle forretningsfejl i PIM."""

    # Klassen har ingen ekstra indhold; den bruges til at fange alle domænefejl samlet
    pass


class InvalidSku(DomainError):
    """SKU'en har ikke det rigtige format."""

    # Ingen ekstra indhold
    pass


class InvalidBomLine(DomainError):
    """En BOM-linje er ugyldig (fx negativ mængde)."""

    # Ingen ekstra indhold
    pass


class DuplicateSku(DomainError):
    """Der findes allerede et produkt med samme SKU."""

    # Ingen ekstra indhold
    pass


class EditDeadlinePassed(DomainError):
    """Redigeringsdeadline er overskredet, og brugeren har ikke udvidede rettigheder."""

    # Ingen ekstra indhold
    pass


class ProductNotValidated(DomainError):
    """Produktet forsøges synkroniseret, før det er valideret."""

    # Ingen ekstra indhold
    pass


class InvalidChange(DomainError):
    """En ændring er ugyldig, fx ukendt felt eller manglende årsag."""

    # Ingen ekstra indhold
    pass


class ProductNotFound(DomainError):
    """Produktet findes ikke."""

    # Ingen ekstra indhold
    pass
