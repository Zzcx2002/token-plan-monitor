"""Account settings tab builder for Windows Tk SettingsDialog."""
from __future__ import annotations

from tkinter import ttk
from typing import Any

from ..core.models import QueryError
from ..providers import get_provider


def build_account_page(dialog: Any, provider: str) -> None:
    for child in dialog.pages["account"].winfo_children():
        child.destroy()
    app = dialog.app
    dialog.provider = provider
    spec = get_provider(provider)
    dialog.provider_var.set(spec.label)
    try:
        dialog.existing = app.storage.load_credentials(provider)
    except QueryError as exc:
        dialog.existing = None
        dialog.messages["account"] = (exc.message, "error")
    panel = dialog._panel("account", "监控服务商")
    dialog.provider_combo = dialog._provider_selector(panel, dialog.provider_var, "account")
    if spec.auth_mode == "local_ls":
        for k in ("access_key", "secret_key", "region"):
            dialog.entries.pop(k, None)
            dialog.errors.pop(k, None)
        local_card = dialog._panel("account", "本地探测（实验性）")
        ttk.Label(
            local_card,
            text=spec.credential_note,
            style="CardMuted.TLabel",
            wraplength=app.px(440),
            justify="left",
        ).grid(row=1, column=0, sticky="w")
        guidance = ttk.Label(
            local_card,
            text=spec.help_text,
            style="CardMuted.TLabel",
            wraplength=app.px(440),
            justify="left",
        )

        def toggle_local_help() -> None:
            if guidance.winfo_manager():
                guidance.grid_remove()
                help_button.configure(text="查看工作原理与边界")
            else:
                guidance.grid(row=3, column=0, sticky="w", pady=(app.px(4), 0))
                help_button.configure(text="收起说明")

        help_button = ttk.Button(
            local_card,
            text="查看工作原理与边界",
            style="CardSecondary.TButton",
            command=toggle_local_help,
        )
        help_button.grid(row=2, column=0, sticky="w", pady=(app.px(6), 0))
        return

    credentials = dialog._panel("account", "账号凭据")
    ttk.Label(
        credentials,
        text=spec.credential_note.format(store=app.storage.credential_store_name),
        style="CardMuted.TLabel",
        wraplength=app.px(440),
    ).grid(row=1, column=0, sticky="w")
    guidance = ttk.Label(
        credentials,
        text=spec.help_text,
        style="CardMuted.TLabel",
        wraplength=app.px(440),
        justify="left",
    )

    def toggle_help() -> None:
        if guidance.winfo_manager():
            guidance.grid_remove()
            help_button.configure(text="如何获取 AK/SK")
        else:
            guidance.grid(row=3, column=0, sticky="w", pady=(app.px(4), 0))
            help_button.configure(text="收起获取说明")

    help_button = ttk.Button(
        credentials, text="如何获取 AK/SK", style="CardSecondary.TButton", command=toggle_help
    )
    help_button.grid(row=2, column=0, sticky="w", pady=(app.px(6), 0))
    ak = dialog.existing.access_key_id if dialog.existing else ""
    region = dialog.settings.region if dialog.settings.provider == provider else spec.default_region
    ak, secret, region = dialog.account_drafts.get(provider, (ak, "", region))
    dialog._entry(credentials, "access_key", spec.access_key_label, ak, 4, style="Mono.TEntry")
    hint = "沿用原 AK 时可留空" if dialog.existing else "必填"
    dialog._entry(credentials, "secret_key", f"{spec.secret_key_label}（{hint}）", secret, 7, secret=True, style="Mono.TEntry")
    dialog._entry(credentials, "region", "地域（Region）", region, 10, style="Mono.TEntry")
