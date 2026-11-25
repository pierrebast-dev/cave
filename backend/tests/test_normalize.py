from ogi.models.entity import EntityType
from ogi.models.provenance import Confidence, higher_confidence
from ogi.services.normalize import normalize_label, normalize_phone, normalize_url, normalize_value


def test_generic_value_trim_collapse_casefold():
    assert normalize_value(EntityType.PERSON, "  Jean   DUPONT \n") == "jean dupont"
    assert normalize_value(EntityType.ORGANIZATION, "Straße AG") == "strasse ag"


def test_host_like_types_strip_trailing_dot_and_slash():
    assert normalize_value(EntityType.DOMAIN, "Example.COM.") == "example.com"
    assert normalize_value(EntityType.SUBDOMAIN, "www.Example.com.") == "www.example.com"
    assert normalize_value(EntityType.URL, "https://Example.com/Path/") == "https://example.com/path"
    assert normalize_value(EntityType.EMAIL_ADDRESS, " John.Doe@Example.com ") == "john.doe@example.com"
    # Other types keep trailing punctuation
    assert normalize_value(EntityType.PERSON, "J. R.") == "j. r."


def test_phone_keeps_digits_and_leading_plus():
    assert normalize_phone("+33 6 12-34.56.78") == "+33612345678"
    assert normalize_value(EntityType.PHONE_NUMBER, "(555) 010-9999") == "5550109999"
    assert normalize_value(EntityType.PHONE_NUMBER, "+1 (555) 010 9999") == normalize_value(
        EntityType.PHONE_NUMBER, "+15550109999"
    )


def test_label_normalization():
    assert normalize_label("  Works   AT ") == "works at"


def test_url_normalization():
    assert normalize_url("HTTPS://Example.ORG/Article/#frag") == "https://example.org/Article"
    assert normalize_url("https://example.org/article?id=1") == "https://example.org/article?id=1"
    assert normalize_url("https://example.org/") == "https://example.org"
    assert normalize_url("   ") == ""


def test_confidence_ordering():
    assert higher_confidence("plausible", "probable") == Confidence.PROBABLE
    assert higher_confidence(Confidence.CONFIRMED, "speculative") == Confidence.CONFIRMED
    assert higher_confidence(None, "speculative") == Confidence.PLAUSIBLE
