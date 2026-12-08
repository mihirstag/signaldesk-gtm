from signaldesk.research.extractors import (
    extract_page,
    extract_same_origin_links,
)


def test_extracts_metadata_headings_and_literal_content_without_navigation() -> None:
    html = """
    <html>
      <head>
        <title>Acme Engineering</title>
        <meta name="description" content="Engineering services for industrial sites">
        <script>window.secret = "not visible";</script>
      </head>
      <body>
        <nav>Products About Contact</nav>
        <main>
          <h1>Industrial engineering</h1>
          <h2>Our services</h2>
          <p>Acme Engineering designs and builds custom industrial facilities
          for manufacturers in Mumbai, India.</p>
        </main>
        <footer>Privacy policy Subscribe</footer>
      </body>
    </html>
    """

    extraction = extract_page(html)

    assert extraction.title == "Acme Engineering"
    assert extraction.meta_description == "Engineering services for industrial sites"
    assert extraction.headings == ("Industrial engineering", "Our services")
    assert any("Mumbai, India" in fact.text for fact in extraction.facts)
    assert all("Privacy policy" not in fact.text for fact in extraction.facts)
    assert all("window.secret" not in fact.text for fact in extraction.facts)
    assert any(fact.category == "business_activity" for fact in extraction.facts)


def test_extracts_metadata_missing_and_malformed_html_safely() -> None:
    extraction = extract_page(
        "<title>Partial page</title><main><p>Unclosed paragraph with useful text."
    )

    assert extraction.title == "Partial page"
    assert extraction.meta_description is None
    assert extraction.headings == ()
    assert extraction.facts


def test_empty_page_produces_no_fabricated_facts() -> None:
    extraction = extract_page("<html><body><nav>Menu</nav></body></html>")

    assert extraction.title is None
    assert extraction.meta_description is None
    assert extraction.headings == ()
    assert extraction.facts == ()


def test_only_same_origin_page_links_are_returned() -> None:
    links = extract_same_origin_links(
        """
        <a href="/about">About</a>
        <a href="https://1.1.1.1/contact">External IP</a>
        <a href="https://other.example/about">External</a>
        <a href="/catalog.pdf">PDF</a>
        <a href="mailto:hello@example.com">Email</a>
        """,
        "https://8.8.8.8/",
    )

    assert links == ("https://8.8.8.8/about",)
