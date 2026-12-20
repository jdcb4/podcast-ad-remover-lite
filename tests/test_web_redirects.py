from app.web.views import safe_local_redirect


def test_safe_local_redirect_preserves_local_paths() -> None:
    assert safe_local_redirect("/admin/access", "/admin/system") == "/admin/access"
    assert (
        safe_local_redirect("/admin/access?tab=users", "/admin/system") == "/admin/access?tab=users"
    )


def test_safe_local_redirect_rejects_external_targets() -> None:
    assert safe_local_redirect("https://evil.example", "/admin/system") == "/admin/system"
    assert safe_local_redirect("//evil.example", "/admin/system") == "/admin/system"
    assert safe_local_redirect("\\\\evil.example\\share", "/admin/system") == "/admin/system"
    assert safe_local_redirect(None, "/admin/system") == "/admin/system"
