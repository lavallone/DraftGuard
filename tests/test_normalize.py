from core.normalize import build_role_regex, canon_role, normalize


def test_ligatures_and_case():
    assert normalize("Veriﬁca del proﬁlo") == "verifica del profilo"


def test_soft_hyphen_removed():
    assert normalize("strut­tura") == "struttura"


def test_dehyphenation_end_of_line():
    assert normalize("informa-\nzione tecnica") == "informazione tecnica"


def test_curly_quotes_and_apostrophes():
    assert normalize("l’analisi “completa”") == "l'analisi \"completa\""


def test_nbsp_and_whitespace_collapse():
    assert normalize("Ing.  Rossi\t\tMario") == "ing. rossi mario"


def test_dashes_unified():
    assert normalize("2–2026 e 3—2027") == "2-2026 e 3-2027"


def test_idempotent():
    once = normalize("Veriﬁca  dell’ele­mento")
    assert normalize(once) == once


def test_canon_role():
    assert canon_role("Ing.") == canon_role("ing") == "ing"
    assert canon_role("P.I.") == "pi"
    assert canon_role(None) == ""


def test_role_regex():
    role_re = build_role_regex(["Ing.", "Arch.", "P.I."])
    assert role_re.match("Ing. Mario Rossi").group(0).strip() == "Ing."
    assert role_re.match("ing Mario Rossi")
    assert role_re.match("P.I. Luca Bianchi")
    assert not role_re.match("Ingegneria strutturale")
