"""Pure Python search core shared by Streamlit and chat adapters."""

from .search import QueryAnswer, answer_query

__all__ = ["QueryAnswer", "answer_query"]
