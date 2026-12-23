from datetime import date

import customtkinter as ctk

from ui.ctk import fonts as ui_fonts
from ui.ctk.dialogs import BaseDialog
from ui.ctk.theme import (
    NEWS_TEXT, NEWS_TITLE,
)


class NewsDialog(BaseDialog):
    """单条新闻条目阅读窗：显示来源与日期，合订形态待拍板（路线 2.5）。"""

    def __init__(self, parent, article):
        super().__init__(parent)
        day = (getattr(article, "date", "") or date.today().isoformat())[:10]
        source = (getattr(article, "source_label", "") or "早报").strip()
        self.title(day)
        self.resizable(False, False)
        self.geometry("450x220")
        self.protocol("WM_DELETE_WINDOW", self._close)

        ctk.CTkLabel(
            self, text=source, font=ui_fonts.ui_font(16, "bold"),
            text_color=NEWS_TITLE
        ).pack(anchor="w", padx=24, pady=(20, 2))
        ctk.CTkLabel(
            self, text=day, font=ui_fonts.ui_font(11),
            text_color=NEWS_TEXT
        ).pack(anchor="w", padx=24, pady=(0, 8))
        ctk.CTkLabel(
            self, text=article.text, wraplength=400, justify="left",
            anchor="w", font=ui_fonts.ui_font(13),
            text_color=NEWS_TEXT
        ).pack(fill="x", padx=24, pady=(0, 18))
        ctk.CTkButton(
            self, text="确定", width=92, height=32,
            command=self._close,
            font=ui_fonts.ui_font(12)
        ).pack(anchor="e", padx=24, pady=10)
        self.bind("<Return>", lambda _event: self._close())
        self.bind("<Escape>", lambda _event: self._close())
        self._show_modal()
