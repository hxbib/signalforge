"""app.color: deterministic colour families and the photo/listing verdict. Pure functions, no network."""
import pytest

from app import color


@pytest.mark.parametrize("text, expected", [
    ("taupe", ["beige"]),
    ("Taupe", ["beige"]),
    ("tan", ["beige"]),
    ("sand", ["beige"]),
    ("khaki", ["beige"]),
    ("beige", ["beige"]),
    ("cream", ["cream"]),
    ("ivory", ["cream"]),
    ("off-white", ["cream"]),
    ("navy", ["blue"]),
    ("grey", ["grey"]),
    ("gray", ["grey"]),
    ("charcoal", ["grey"]),
])
def test_lexicon_from_the_contract(text, expected):
    assert color.words(text) == expected


def test_every_family_names_itself():
    assert color.FAMILIES == ("beige", "cream", "blue", "grey", "black", "white", "brown", "red", "pink",
                              "orange", "yellow", "green", "purple", "silver", "gold")
    for family in color.FAMILIES:
        assert color.words(family) == [family]
        assert color.words(family.upper()) == [family]
        assert color.LEXICON[family][0] == family


@pytest.mark.parametrize("text", ["off-white", "Off-White", "off white", "OFF WHITE", "offwhite", "off\u2013white"])
def test_off_white_is_cream_and_never_also_white(text):
    assert color.words(text) == ["cream"]
    assert color.terms(text) == ["off-white"]


def test_off_white_needs_the_two_words_together():
    assert color.words("off  white") == ["white"]              # two spaces: not one term
    assert color.words("20% off white tees") == ["white"]      # a discount, not a shade
    assert color.words("lights off, white walls") == ["white"]
    assert color.words("Offwhiteish") == []


def test_navy_blue_is_one_family():
    assert color.words("navy blue") == ["blue"]
    assert color.words("Navy Blue / Navy") == ["blue"]
    assert color.terms("navy blue") == ["navy", "blue"]


def test_repeated_colour_counts_once():
    assert color.words("White/White/White") == ["white"]
    assert color.words("adidas - Men - Ultraboost 1.0 - White/White/White") == ["white"]


@pytest.mark.parametrize("title, expected", [
    ("Core Black / Cloud White / Grey Six", ["black", "white", "grey"]),
    ("Adidas Men's Ultraboost 1.0 Grey Blue Shoes JR3148", ["grey", "blue"]),
    ("Adidas Men's Ultraboost 1.0 Shoes Beige White ID9666", ["beige", "white"]),
    ("UltraBoost 1.0 \"Wonder Taupe\" HQ3855", ["beige"]),
    ("Adidas Men's Ultraboost 1.0 Shoes Wonder Taupe Aluminum HQ3855", ["beige"]),
    ("adidas Ultraboost 1.0 'Triple White 2023' HQ4202", ["white"]),
    ("adidas Ultraboost 1.0 'Double Black' HQ4201", ["black"]),
    ("Red-Gold (Silver trim), pink;purple.ORANGE", ["red", "gold", "silver", "pink", "purple", "orange"]),
    ("Tan/Brown leather, green_yellow strap", ["beige", "brown", "green", "yellow"]),
    ("Charcoal Grey & Burgundy", ["grey", "red"]),
    ("Olive, Lilac and Lavender", ["green", "purple"]),
])
def test_multi_colour_titles_in_order_of_first_appearance(title, expected):
    assert color.words(title) == expected


@pytest.mark.parametrize("text", [
    "Blackwell", "Redmond", "Blackwell Redmond", "Greyhound", "Whitening strips", "Goldfish", "Silverware",
    "Greenworks 40V", "Pinkfong", "Brownie mix", "Sandals", "Sandisk Extreme", "Tangent", "Stand", "Bluetooth",
    "Orangetheory", "Creamy", "Navyboot", "Khakis", "Reds", "Blues Traveler", "Golden", "Yellowstone",
    "Purpleheart", "Bored", "Hundred", "Titan", "Satan", "Thousand", "red5", "5red", "RED2GO", "Tan123",
])
def test_no_colour_inside_a_longer_word(text):
    assert color.words(text) == []
    assert color.terms(text) == []


@pytest.mark.parametrize("text", ["Mrs. Brown's Boys", "Gold\u2019s Gym", "White's Boots", "Green's"])
def test_a_possessive_name_is_not_a_colour(text):
    assert color.words(text) == []


def test_possessive_elsewhere_does_not_hide_a_colour():
    assert color.words("Men's Black Runner") == ["black"]
    assert color.words("Levi's red tab") == ["red"]
    assert color.words("'White' edition") == ["white"]


def test_punctuation_and_separators_are_word_boundaries():
    assert color.words("(Black)") == ["black"]
    assert color.words("wonder_taupe") == ["beige"]
    assert color.words("grey\u2013blue") == ["grey", "blue"]
    assert color.words("Colour:Red") == ["red"]
    assert color.words("black\nwhite") == ["black", "white"]


def test_accepts_a_string_or_a_list_and_ignores_everything_else():
    assert color.words(["beige", "taupe", "monochromatic"]) == ["beige"]
    assert color.words(("white", "navy")) == ["white", "blue"]
    assert color.words(["white", 3, None, {"x": "red"}, "navy"]) == ["white", "blue"]
    assert color.words(["beige", "taupe", "monochromatic"] + ["adidas Ultraboost 1.0 Running Shoes"]) == ["beige"]
    for nothing in (None, "", [], (), 5, 1.5, {"a": "red"}, b"red", ["", "  "]):
        assert color.words(nothing) == []


def test_words_is_stable_on_its_own_output():
    for text in ("navy blue and off-white", "Wonder Taupe", "charcoal / gray / black"):
        families = color.words(text)
        assert color.words(families) == families


def test_terms_keep_the_lexicon_spelling_in_order():
    assert color.terms(["beige", "taupe", "monochromatic"]) == ["beige", "taupe"]
    assert color.terms("GRAY and Grey") == ["gray", "grey"]
    assert color.terms("no colour here") == []


@pytest.mark.parametrize("text, expected", [
    (["beige", "taupe", "monochromatic"], ["taupe"]),       # the shade Neon gave beats the bare family
    (["taupe", "beige"], ["taupe"]),
    ("beige", ["beige"]),
    ("navy blue and white", ["navy", "white"]),
    ("charcoal grey", ["charcoal"]),
    ("black and gray", ["black", "gray"]),
    ("off-white", ["off-white"]),
    ("tan and sand", ["tan"]),                               # first shade of a family wins
    ("monochromatic", []),
])
def test_specific_gives_one_most_specific_word_per_family(text, expected):
    assert color.specific(text) == expected


def test_verdict_match_conflict_unknown():
    assert color.verdict(["beige"], ["beige"]) == "match"
    assert color.verdict(["beige"], ["white", "beige"]) == "match"          # they share a family
    assert color.verdict(["black", "white"], ["grey", "white"]) == "match"
    assert color.verdict(["beige"], ["white"]) == "conflict"                 # both non-empty, disjoint
    assert color.verdict(["beige", "cream"], ["white", "black"]) == "conflict"
    assert color.verdict([], ["white"]) == "unknown"
    assert color.verdict(["beige"], []) == "unknown"
    assert color.verdict([], []) == "unknown"
    assert color.verdict(None, None) == "unknown"


def test_verdict_for_the_taupe_photo():
    photo = color.words(["beige", "taupe", "monochromatic"] + ["adidas Ultraboost 1.0 Running Shoes"])
    assert photo == ["beige"]
    assert color.verdict(photo, color.words("UltraBoost 1.0 Wonder Taupe HQ3855")) == "match"
    assert color.verdict(photo, color.words("adidas - Men - Ultraboost 1.0 - White/White/White")) == "conflict"
    assert color.verdict(photo, color.words("Ultraboost 1.0 Shoes")) == "unknown"


def test_verdict_reads_raw_colour_words_too():
    assert color.verdict(["taupe"], ["beige"]) == "match"
    assert color.verdict("navy", ["blue"]) == "match"
    assert color.verdict(["monochromatic"], ["white"]) == "unknown"         # not a colour: nothing to compare
    assert color.verdict(["ivory"], ["white"]) == "conflict"                 # cream and white are separate families


def test_verdict_is_symmetric():
    pairs = [(["beige"], ["white"]), (["beige"], ["beige", "white"]), ([], ["white"]), (["red", "blue"], ["blue"])]
    for a, b in pairs:
        assert color.verdict(a, b) == color.verdict(b, a)


@pytest.mark.parametrize("text", ["\u017fand", "\u0131vory", "\u0130vory", "\u017filver ring", "re\u0301d",
                                  "bl\u200back", "\u0441ream", "\uff52\uff45\uff44"])
def test_look_alike_letters_are_not_colours_and_never_raise(text):
    assert color.words(text) == []
    assert color.terms(text) == [] and color.specific(text) == []
    assert color.verdict(text, ["white"]) == "unknown"


def test_any_text_is_data_and_never_an_error():
    probes = [chr(cp) for cp in range(0x250)] + ["\u2010", "\u2019", "\u212a", "\u1e9e", "\ufb05", "\U0001f600",
                                                   "\n", "\x00", "%s", "{0}", "\\", "(?:", "[", "'s"]
    for ch in probes:
        for term in ("sand", "ivory", "off-white", "black", "silver", "tan", "gray"):
            for text in (ch + term, term + ch, term[:1] + ch + term[1:], term.upper() + ch, ch.join(term), ch * 3):
                found = color.words(text)
                assert set(found) <= set(color.FAMILIES) and len(found) == len(set(found))
                assert color.verdict(text, text) in ("match", "unknown")
