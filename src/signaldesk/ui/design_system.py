"""Shared SignalDesk visual tokens and Streamlit styling."""

DESIGN_CSS = """
<style>
:root {
  --sd-ink: #17212f;
  --sd-muted: #657386;
  --sd-accent: #1d5f86;
  --sd-surface: #ffffff;
  --sd-canvas: #f5f7fa;
  --sd-border: #e2e8ef;
}

html, body, [class*="css"] {
  font-family: Inter, "Segoe UI", Roboto, sans-serif;
  color: var(--sd-ink);
}

[data-testid="stAppViewContainer"] {
  background: var(--sd-canvas);
}

[data-testid="stHeader"] {
  background: transparent;
}

[data-testid="stSidebar"] {
  background: var(--sd-surface);
  border-right: 1px solid var(--sd-border);
}

[data-testid="stSidebar"] > div:first-child {
  padding-top: 1.2rem;
}

.block-container {
  max-width: 1440px;
  padding-top: 2rem;
  padding-bottom: 3rem;
}

h1, h2, h3 {
  color: var(--sd-ink);
  letter-spacing: -0.025em;
}

h1 {
  font-size: 2rem;
  font-weight: 650;
  line-height: 1.2;
}

[data-testid="stCaptionContainer"] {
  color: var(--sd-muted);
}

[data-testid="stAlert"] {
  border-radius: 0.6rem;
}

.sd-brand {
  color: var(--sd-ink);
  font-size: 1.25rem;
  font-weight: 700;
  letter-spacing: -0.03em;
  margin: 0 0 0.1rem 0;
}

.sd-brand-subtitle {
  color: var(--sd-muted);
  font-size: 0.78rem;
  margin: 0 0 1.2rem 0;
}
</style>
"""
