from applyfirst.tailor.contract import ScreeningQA, TailoredPackage
from applyfirst.tailor.plain import keep_greeting, keep_links, plain_package, plain_words


def test_stiff_words_become_plain():
    assert plain_words("I leverage AI tools to optimize code.") == "I use AI tools to improve code."
    assert plain_words("The employer is seeking a proficient developer.") == "The employer wants a skilled developer."
    assert plain_words("build modern, scalable web apps") == "build modern web apps"
    assert plain_words("build scalable Next.js apps") == "build Next.js apps"
    assert plain_words("Leveraging Claude, I ship fast") == "Using Claude, I ship fast"


def test_dashes_in_sentences_become_commas():
    assert plain_words("Fast work — real results") == "Fast work, real results"


def test_links_and_plain_text_are_untouched():
    text = "See https://example.com/optimize-leverage and sweetblooms.ph (shop)"
    assert plain_words(text) == text
    assert plain_words("") == ""


def test_package_cleans_letter_digest_and_answers_but_not_subject():
    pkg = TailoredPackage(
        digest="They are seeking robust code.",
        application_subject="Web Developer – Omhar Regidor",
        screening_questions=[ScreeningQA(question="Git?", drafted_answer="I utilize Git daily.")],
        cover_letter="Hi. I leverage n8n.",
    )
    out = plain_package(pkg)
    assert out.digest == "They want solid code."
    assert out.screening_questions[0].drafted_answer == "I use Git daily."
    assert out.cover_letter == "Hi. I use n8n."
    assert out.application_subject == "Web Developer – Omhar Regidor"


def test_required_opening_word_is_kept_exactly():
    pkg = TailoredPackage(compliance_token="LEVERAGE", cover_letter="LEVERAGE Hi, I leverage AI.")
    assert plain_package(pkg).cover_letter == "LEVERAGE Hi, I use AI."


BASE = "Hi, I'm Ana. I build apps.\n\nWhat I've built:\n• Shop"


def test_greeting_is_kept_word_for_word():
    letter = "Hi, I'm Ana. I build apps. I also love Next.js.\n\nWhat I've built:\n• Shop"
    assert keep_greeting(letter, BASE) == BASE


def test_opener_above_the_greeting_is_dropped_but_the_required_word_stays():
    letter = "You need a dev. See my shop.\n\nHi, I'm Ana. I build apps.\n\nWhat I've built:\n• Shop"
    assert keep_greeting(letter, BASE) == BASE
    assert keep_greeting("BLUE\n\n" + letter, BASE, "BLUE") == "BLUE\n\n" + BASE


def test_letter_without_the_greeting_is_left_alone():
    assert keep_greeting("Dear team, hello.", BASE) == "Dear team, hello."
    assert keep_greeting("Hello", "") == "Hello"


def test_ai_paragraph_under_the_greeting_is_dropped():
    letter = "Hi, I'm Ana. I build apps.\n\nI also use AI tools a lot.\n\nWhat I've built:\n• Shop"
    assert keep_greeting(letter, BASE) == BASE


def test_availability_line_and_reordered_sections_stay():
    base = "Hi, I'm Ana.\n\nWhat I've built:\n• Shop\n\nAI automations:\n• Bot"
    letter = "Hi, I'm Ana.\n\nAI automations:\n• Bot\n\nWhat I've built:\n• Shop\n\nAvailability: now"
    assert keep_greeting(letter, base) == letter
    letter2 = "Hi, I'm Ana.\n\nAvailability: now\n\nWhat I've built:\n• Shop"
    assert keep_greeting(letter2, base) == letter2


LINKS = ("Mobile app:\n• Noxa Loyalty, rewards app (noxaloyalty.com)\n"
         "App Store: https://apps.apple.com/ph/app/noxaloyalty/id6760211721\n"
         "• SweetBlooms, online shop (sweetblooms.ph)\nPortfolio: https://omharregidor.vercel.app/")


def test_a_garbled_saved_link_is_put_back():
    letter = LINKS.replace("https://apps.apple.com", "https://apps.apps.apple.com")
    assert keep_links(letter, LINKS) == LINKS
    assert keep_links(LINKS.replace("(sweetblooms.ph)", "(sweetbloom.ph)"), LINKS) == LINKS


def test_correct_and_unrelated_links_are_left_alone():
    assert keep_links(LINKS, LINKS) == LINKS
    extra = LINKS + "\nAs asked: https://forms.example.org/apply and example.org, e.g. hi@noxaloyalty.com."
    assert keep_links(extra, LINKS) == extra
    assert keep_links("See https://x.io", "") == "See https://x.io"
    # Tool names look like domains, and a different tool is not a typo of a saved one.
    assert keep_links("Tools: Nuxt.js", "Tools: Next.js") == "Tools: Nuxt.js"
