from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Literal

import streamlit as st

CardTone = Literal["good", "info", "warning", "muted"]
FieldTone = Literal["positive", "negative", "partial", "missing", "neutral"]


@dataclass(frozen=True)
class SummaryCard:
    title: str
    value: str
    description: str
    meta: str = ""
    tone: CardTone = "info"
    ltr_value: bool = False


@dataclass(frozen=True)
class DetailField:
    label: str
    value: str
    ltr_value: bool = False
    tone: FieldTone = "neutral"
    multiline: bool = False


@dataclass(frozen=True)
class DetailCard:
    title: str
    subtitle: str
    fields: tuple[DetailField, ...]
    interpretation: str
    tone: CardTone = "info"
    symbol: str = ""


CARD_CSS = """
<style>
.bmi-card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 0.85rem;
  margin: 0.6rem 0 1rem;
  align-items: stretch;
}
.bmi-summary-card {
  box-sizing: border-box;
  min-width: 0;
  min-height: 148px;
  padding: 0.9rem 1rem;
  border: 1px solid #d7dde5;
  border-right: 6px solid #3973ac;
  border-radius: 0.75rem;
  background: #ffffff;
  color: #17212b;
}
.bmi-card-good { border-right-color: #16803b; background: #f1faf4; }
.bmi-card-info { border-right-color: #3973ac; background: #f4f8fc; }
.bmi-card-warning { border-right-color: #d99b00; background: #fff9e8; }
.bmi-card-muted { border-right-color: #7b8794; background: #f5f6f8; }
.bmi-card-title {
  font-size: 0.88rem;
  font-weight: 700;
  line-height: 1.45;
  color: #4b5663;
  margin-bottom: 0.45rem;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: normal;
}
.bmi-card-value {
  display: block;
  font-size: clamp(1.5rem, 2vw, 1.875rem);
  font-weight: 800;
  line-height: 1.35;
  margin-bottom: 0.35rem;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: normal;
}
.bmi-card-value-ltr {
  direction: ltr;
  unicode-bidi: isolate;
  text-align: right;
  font-family: Consolas, "Courier New", monospace;
  letter-spacing: 0.02em;
}
.bmi-card-meta {
  font-size: 0.84rem;
  font-weight: 700;
  color: #586575;
  line-height: 1.4;
  white-space: normal;
  overflow-wrap: anywhere;
}
.bmi-card-description {
  margin-top: 0.35rem;
  font-size: 0.9rem;
  color: #667282;
  line-height: 1.5;
  white-space: normal;
  overflow-wrap: anywhere;
}
.bmi-result-list {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 1rem;
  margin: 0.65rem 0 1.25rem;
}
.bmi-detail-card {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 1.15rem 1.25rem;
  border: 1px solid #d7dde5;
  border-right: 6px solid #3973ac;
  border-radius: 0.8rem;
  background: #fff;
  color: #17212b;
}
.bmi-detail-card.bmi-card-good { border-right-color: #16803b; background: #f7fcf8; }
.bmi-detail-card.bmi-card-warning { border-right-color: #d99b00; background: #fffdf5; }
.bmi-detail-card.bmi-card-muted { border-right-color: #7b8794; background: #fafbfc; }
.bmi-detail-heading {
  font-size: 1.15rem;
  font-weight: 800;
  line-height: 1.5;
  white-space: normal;
  overflow-wrap: anywhere;
}
.bmi-detail-subtitle {
  margin-top: 0.15rem;
  color: #586575;
  font-size: 0.95rem;
  line-height: 1.5;
}
.bmi-detail-fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 0.75rem;
  margin-top: 0.9rem;
}
.bmi-detail-field {
  min-width: 0;
  padding: 0.7rem 0.8rem;
  border-radius: 0.55rem;
  background: rgba(57, 115, 172, 0.065);
}
.bmi-detail-label {
  color: #667282;
  font-size: 0.84rem;
  font-weight: 700;
  line-height: 1.45;
}
.bmi-detail-value {
  margin-top: 0.2rem;
  font-size: 1rem;
  font-weight: 750;
  line-height: 1.5;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: normal;
}
.bmi-detail-value-multiline { white-space: pre-line; }
.bmi-field-positive .bmi-detail-value { color: #16803b; }
.bmi-field-negative .bmi-detail-value { color: #b42318; }
.bmi-field-partial .bmi-detail-value { color: #9a6700; }
.bmi-field-missing .bmi-detail-value { color: #667282; }
.bmi-detail-interpretation {
  margin-top: 0.9rem;
  padding: 0.8rem 0.9rem;
  border-radius: 0.55rem;
  background: #f1f4f8;
  font-size: 0.95rem;
  line-height: 1.75;
  white-space: normal;
  overflow-wrap: anywhere;
}
.bmi-ltr {
  direction: ltr;
  unicode-bidi: isolate;
  text-align: right;
  font-family: Consolas, "Courier New", monospace;
}
div[data-testid="stMetric"] [data-testid="stMetricValue"] {
  white-space: normal !important;
  overflow-wrap: anywhere !important;
  word-break: normal !important;
}
div[data-testid="stMetric"] {
  min-height: 132px;
}
@media (max-width: 1100px) {
  .bmi-card-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (min-width: 1101px) {
  .bmi-card-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
@media (max-width: 600px) {
  .bmi-card-grid { grid-template-columns: minmax(0, 1fr); }
  .bmi-summary-card { min-height: 132px; }
  .bmi-card-value { font-size: 1.35rem; }
}
</style>
"""


def card_columns_for_width(width: int) -> int:
    if width <= 600:
        return 1
    if width <= 1100:
        return 2
    return 4


def render_summary_cards(cards: list[SummaryCard]) -> None:
    rendered = []
    for card in cards:
        value_class = " bmi-card-value-ltr" if card.ltr_value else ""
        meta = f'<div class="bmi-card-meta">{escape(card.meta)}</div>' if card.meta else ""
        rendered.append(
            f'<section class="bmi-summary-card bmi-card-{card.tone}">'
            f'<div class="bmi-card-title">{escape(card.title)}</div>'
            f'<div class="bmi-card-value{value_class}">{escape(card.value)}</div>'
            f"{meta}"
            f'<div class="bmi-card-description">{escape(card.description)}</div>'
            "</section>"
        )
    st.markdown(
        CARD_CSS + '<div class="bmi-card-grid">' + "".join(rendered) + "</div>",
        unsafe_allow_html=True,
    )


def _label_html(label: str) -> str:
    rendered = escape(label)
    for token in ("Funding", "CVD", "OI", "USDT", "USD-M"):
        rendered = rendered.replace(token, f'<span class="bmi-ltr">{token}</span>')
    return rendered


def render_detail_cards(cards: list[DetailCard]) -> None:
    rendered = []
    for card in cards:
        fields = []
        for field in card.fields:
            value_class = " bmi-ltr" if field.ltr_value else ""
            if field.multiline:
                value_class += " bmi-detail-value-multiline"
            fields.append(
                f'<div class="bmi-detail-field bmi-field-{field.tone}">'
                f'<div class="bmi-detail-label">{_label_html(field.label)}</div>'
                f'<div class="bmi-detail-value{value_class}">'
                f"{escape(field.value)}</div></div>"
            )
        symbol = f'<span class="bmi-ltr">{escape(card.symbol)}</span> — ' if card.symbol else ""
        rendered.append(
            f'<article class="bmi-detail-card bmi-card-{card.tone}">'
            f'<div class="bmi-detail-heading">{symbol}{escape(card.title)}</div>'
            f'<div class="bmi-detail-subtitle">{escape(card.subtitle)}</div>'
            f'<div class="bmi-detail-fields">{"".join(fields)}</div>'
            f'<div class="bmi-detail-interpretation">'
            f"{escape(card.interpretation)}</div></article>"
        )
    st.markdown(
        CARD_CSS + '<div class="bmi-result-list">' + "".join(rendered) + "</div>",
        unsafe_allow_html=True,
    )
