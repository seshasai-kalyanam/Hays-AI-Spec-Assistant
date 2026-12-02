"""Layout CSS. Color comes from Streamlit's ⋮ menu System / Light / Dark themes."""

from __future__ import annotations

import streamlit as st

_LAYOUT_CSS = r"""
<style>
  .block-container {
    padding-top: 3rem;
    padding-bottom: 1rem;
  }
  .hays-app-header {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    min-height: 56px;
    padding: 0 0 0.2rem 0;
    margin: 0;
    overflow: visible;
  }
  .hays-app-header img {
    width: 56px;
    height: auto;
    flex-shrink: 0;
    display: block;
  }
  .hays-app-header-text {
    min-width: 0;
  }
  .hays-app-header h3 {
    margin: 0;
    padding: 0;
    font-size: 1.375rem;
    font-weight: 600;
    line-height: 1.35;
    color: inherit;
    overflow: visible;
  }
  [data-testid="stElementContainer"]:has(.hays-app-header),
  [data-testid="stMarkdownContainer"]:has(.hays-app-header) {
    overflow: visible !important;
    flex: 0 0 auto !important;
    height: auto !important;
    min-height: 4.1rem !important;
    margin-bottom: 0.35rem !important;
  }
  [class*='st-key-hays_chat_column'] .hays-app-header {
    min-height: 48px;
    gap: 0.45rem;
  }
  [class*='st-key-hays_chat_column'] .hays-app-header img {
    width: 48px;
  }
  [class*='st-key-hays_chat_column'] .hays-app-header h3 {
    font-size: 1.25rem;
    line-height: 1.3;
  }
  [class*='st-key-hays_chat_column'] [data-testid="stElementContainer"]:has(.hays-app-header),
  [class*='st-key-hays_chat_column'] [data-testid="stMarkdownContainer"]:has(.hays-app-header) {
    flex: 0 0 auto !important;
    min-height: 3.4rem !important;
    margin-bottom: 0.2rem !important;
  }
  [data-testid="stCaptionContainer"] {
    margin-top: 0;
    margin-bottom: 0.05rem;
  }
  [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] > [data-testid="stVerticalBlockBorderWrapper"] {
    gap: 0.3rem;
  }
  [data-testid="stMainBlockContainer"] [data-testid="stElementContainer"] {
    margin-bottom: 0.1rem;
  }
  [data-testid="stFileUploader"] [data-testid="stFileUploaderDropzone"] {
    padding: 0.25rem 0.5rem;
    min-height: 0;
  }
  [data-testid="stFileUploader"] [data-testid="stFileUploaderFile"] {
    margin-bottom: 0;
  }
  [data-testid="stChatMessage"] {
    padding-top: 0.25rem;
    padding-bottom: 0.25rem;
    gap: 0.35rem;
  }
  [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] p {
    margin-bottom: 0.35rem;
  }
  [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] p:last-child {
    margin-bottom: 0;
  }
  section[data-testid="stSidebar"] [data-baseweb="block"] {
    font-size: 0.9rem;
  }
  [data-testid="stChatInput"] {
    border-radius: 1.25rem !important;
  }
  [data-testid="stChatInput"] textarea,
  [data-testid="stChatInput"] input {
    border-radius: 1.25rem !important;
  }
  section[data-testid="stSidebar"] [data-testid="stBaseButton-tertiary"] {
    min-height: 2.1rem;
    font-weight: 400;
    text-align: left;
    justify-content: flex-start;
  }
  section[data-testid="stSidebar"] [data-testid="stBaseButton-tertiary"]:hover:not(:disabled) {
    text-decoration: underline;
  }
  section[data-testid="stSidebar"] [class*='st-key-hays_recents_scroll'] {
    padding-right: 0.1rem;
  }
  .hays-recents-scroll {
    max-height: min(42vh, 18rem);
    overflow-y: auto;
    padding-right: 0.1rem;
  }
  .hays-pill-row {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 0.4rem 0.5rem;
    margin: 0.9rem 0 0.25rem 0;
  }
  [class*='st-key-hays_citation_sources'] [data-testid='stElementContainer'] {
    margin-bottom: 0 !important;
  }
  [class*='st-key-hays_citation_sources'] p {
    margin: 0 !important;
    line-height: 1.35;
  }
  [class*='st-key-hays_citation_sources'] [data-testid='stBaseButton-secondary'] {
    min-height: 1.75rem;
    padding-top: 0.15rem;
    padding-bottom: 0.15rem;
    white-space: nowrap;
  }
  [class*='st-key-hays_page_nav'] p {
    white-space: nowrap;
    margin: 0;
  }
  [class*='st-key-hays_workspace'] [data-testid='stColumn'] {
    min-width: 0;
  }
  [class*='st-key-hays_spec_picker'],
  [data-testid='stLayoutWrapper']:has([class*='st-key-hays_spec_picker']),
  [data-testid='stElementContainer']:has([class*='st-key-hays_spec_picker']) {
    flex: 0 0 auto !important;
    min-height: auto !important;
    height: auto !important;
    overflow: visible !important;
  }
  [class*='st-key-hays_spec_picker'] {
    padding: 0.35rem 0.65rem 0.4rem;
  }
  [class*='st-key-hays_spec_picker'] [data-testid='stElementContainer'] {
    margin-bottom: 0.1rem !important;
    overflow: visible !important;
  }
  [class*='st-key-hays_spec_picker'] [data-testid='stCaptionContainer'] {
    margin: 0 0 0.15rem 0 !important;
    padding: 0 !important;
    overflow: visible !important;
  }
  [class*='st-key-hays_spec_picker'] [data-testid='stCaptionContainer'] p {
    font-size: 0.85rem !important;
    font-weight: 600;
    line-height: 1.3;
    margin: 0 !important;
    white-space: normal;
    overflow: visible;
  }
  [class*='st-key-hays_spec_picker'] [data-testid='stWidgetLabel'] {
    margin-bottom: 0.15rem !important;
  }
  [class*='st-key-hays_spec_picker'] [data-testid='stWidgetLabel'] p {
    font-size: 0.8rem !important;
    line-height: 1.2 !important;
    margin: 0 !important;
  }
  [class*='st-key-hays_spec_picker'] [data-baseweb='select'] > div {
    min-height: 2.4rem;
    overflow: visible;
  }
  [data-testid='stMainBlockContainer']:has([class*='st-key-hays_workspace']) {
    height: 100vh;
    max-height: 100vh;
    overflow: hidden;
    display: flex;
    flex-direction: column;
    box-sizing: border-box;
    padding-top: 2.4rem;
    padding-bottom: 0.2rem;
  }
  [data-testid='stMainBlockContainer']:has([class*='st-key-hays_workspace']) > div,
  [data-testid='stLayoutWrapper']:has([class*='st-key-hays_workspace']) {
    flex: 1 1 auto !important;
    min-height: 0 !important;
    height: 100% !important;
    display: flex !important;
    flex-direction: column !important;
  }
  [class*='st-key-hays_workspace'] {
    flex: 1 1 auto !important;
    min-height: 0 !important;
    height: 100% !important;
  }
  [class*='st-key-hays_workspace'] [data-testid='stHorizontalBlock'] {
    flex: 1 1 auto;
    height: 100%;
    min-height: 0;
    align-items: stretch;
  }
  [class*='st-key-hays_workspace'] [data-testid='stColumn'],
  [class*='st-key-hays_workspace'] [data-testid='stColumn'] > [data-testid='stVerticalBlock'] {
    height: 100%;
    min-height: 0;
  }
  [data-testid='stLayoutWrapper']:has([class*='st-key-hays_chat_column']) {
    flex: 1 1 auto !important;
    height: 100% !important;
    min-height: 0 !important;
    display: flex !important;
    flex-direction: column !important;
  }
  [class*='st-key-hays_chat_column'] {
    flex: 1 1 auto !important;
    height: 100% !important;
    min-height: 0 !important;
    display: flex !important;
    flex-direction: column !important;
  }
  [class*='st-key-hays_chat_transcript'] {
    padding-right: 0.35rem;
  }
  [class*='st-key-clear_chat_inline'] button {
    white-space: nowrap;
  }
  [class*='st-key-hays_chat_column'] [data-testid='stElementContainer']:has([data-testid='stFileUploader']),
  [class*='st-key-hays_chat_column'] [data-testid='stElementContainer']:has([data-testid='stChatInput']) {
    flex: 0 0 auto !important;
  }
  [data-testid='stLayoutWrapper']:has([class*='st-key-hays_chat_transcript']) {
    flex: 1 1 auto !important;
    height: auto !important;
    min-height: 0 !important;
    max-height: none !important;
    display: flex !important;
    flex-direction: column !important;
  }
  [class*='st-key-hays_chat_transcript'] {
    flex: 1 1 auto !important;
    min-height: 0 !important;
    height: auto !important;
    max-height: none !important;
    overflow-y: auto !important;
  }
  [data-testid='stLayoutWrapper']:has([class*='st-key-hays_source_panel']) {
    flex: 1 1 auto !important;
    height: 100% !important;
    min-height: 0 !important;
    max-height: none !important;
    display: flex !important;
    flex-direction: column !important;
  }
  [class*='st-key-hays_source_panel'] {
    flex: 1 1 auto !important;
    height: 100% !important;
    min-height: 0 !important;
    max-height: 100% !important;
    display: flex !important;
    flex-direction: column !important;
    box-sizing: border-box;
    border: 1px solid color-mix(in srgb, currentColor 18%, transparent);
    border-radius: 0.7rem;
    padding: 0.45rem 0.7rem 0.55rem;
    overflow-y: auto !important;
    overflow-x: hidden !important;
  }
  @media (max-width: 1100px) {
    [data-testid='stMainBlockContainer']:has([class*='st-key-hays_workspace']) {
      height: auto;
      max-height: none;
      overflow: visible;
    }
    [class*='st-key-hays_workspace'] [data-testid='stHorizontalBlock'] {
      flex-wrap: wrap;
      height: auto;
    }
    [data-testid='stLayoutWrapper']:has([class*='st-key-hays_chat_transcript']),
    [class*='st-key-hays_chat_transcript'],
    [data-testid='stLayoutWrapper']:has([class*='st-key-hays_source_panel']),
    [class*='st-key-hays_source_panel'] {
      height: 70vh !important;
      max-height: 70vh !important;
    }
  }
</style>
"""


def inject_gpt_inspired_layout_css() -> None:
    st.markdown(_LAYOUT_CSS, unsafe_allow_html=True)
