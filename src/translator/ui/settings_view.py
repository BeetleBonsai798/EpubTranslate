"""Global settings: configure the active provider, model, and core tuning."""

import logging

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ..api import ModelFetcher, OpenRouterFetcher
from ..providers import PROVIDERS
from .fetch_dialogs import ModelPickerDialog, ProviderPickerDialog

logger = logging.getLogger(__name__)


def _to_number(text, fallback):
    try:
        return type(fallback)(text)
    except (TypeError, ValueError):
        return fallback


def _section_sep():
    sep = QFrame()
    sep.setObjectName("SectionSep")
    sep.setFrameShape(QFrame.HLine)
    return sep


def _section_header(text):
    label = QLabel(text)
    label.setObjectName("H2")
    return label


class SettingsView(QWidget):
    def __init__(self, controller, on_saved=None):
        super().__init__()
        self.controller = controller
        self._on_saved = on_saved
        self._fetcher = None
        cfg = controller.config

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        title = QLabel("Settings")
        title.setObjectName("H1")
        root.addWidget(title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        form = QFormLayout(body)
        form.setSpacing(12)

        # ── Provider ──────────────────────────────────────────
        form.addRow(_section_header("Provider"))

        self.endpoint = QComboBox()
        for key in PROVIDERS:
            self.endpoint.addItem(PROVIDERS[key].display_name, key)
        self._select_combo(self.endpoint, cfg.get("endpoint_type", "openrouter"))
        self.endpoint.currentIndexChanged.connect(self._rebind_provider)
        form.addRow("Endpoint", self.endpoint)

        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.Password)
        form.addRow("API key", self.api_key)
        self.url = QLineEdit()
        form.addRow("Endpoint URL", self.url)

        self.model = QLineEdit()
        self.fetch_model_btn = QPushButton("Fetch models")
        self.fetch_model_btn.clicked.connect(self._fetch_models)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.fetch_model_btn)
        form.addRow("Model", model_row)

        self.providers = QLineEdit()
        self.fetch_providers_btn = QPushButton("Fetch providers")
        self.fetch_providers_btn.clicked.connect(self._fetch_providers)
        providers_row = QHBoxLayout()
        providers_row.addWidget(self.providers, 1)
        providers_row.addWidget(self.fetch_providers_btn)
        form.addRow("Providers (csv)", providers_row)

        # ── Sampling ──────────────────────────────────────────
        form.addRow(_section_sep())
        form.addRow(_section_header("Sampling"))

        self.temperature = QLineEdit(str(cfg.get("temperature", 0.9)))
        form.addRow("Temperature", self.temperature)
        self.top_p = QLineEdit(str(cfg.get("top_p", 0.95)))
        form.addRow("Top P", self.top_p)
        self.top_k = QLineEdit(str(cfg.get("top_k", 0)))
        form.addRow("Top K", self.top_k)
        self.frequency_penalty = QLineEdit(str(cfg.get("frequency_penalty", 0.0)))
        form.addRow("Frequency penalty", self.frequency_penalty)

        # ── Tokens & Limits ───────────────────────────────────
        form.addRow(_section_sep())
        form.addRow(_section_header("Tokens & Limits"))

        self.chunk_tokens = QLineEdit(str(cfg.get("chunk_tokens", 7000)))
        form.addRow("Chunk tokens", self.chunk_tokens)
        self.max_tokens = QLineEdit(str(cfg.get("max_tokens", 12000)))
        form.addRow("Max tokens", self.max_tokens)
        self.timeout = QLineEdit(str(cfg.get("timeout", 10.0)))
        form.addRow("Timeout (s)", self.timeout)
        self.retries = QLineEdit(str(cfg.get("retries_per_provider", 2)))
        form.addRow("Retries per provider", self.retries)
        self.max_concurrent = QLineEdit(str(cfg.get("max_concurrent_chapters", 4)))
        form.addRow("Max concurrent", self.max_concurrent)
        self.previous_toc_count = QLineEdit(str(cfg.get("previous_toc_count", 10)))
        form.addRow("Previous TOC entries", self.previous_toc_count)

        # ── Reasoning ─────────────────────────────────────────
        form.addRow(_section_sep())
        form.addRow(_section_header("Reasoning"))

        self.reasoning_enabled = QCheckBox("Enable reasoning")
        self.reasoning_enabled.setChecked(bool(cfg.get("reasoning_enabled", False)))
        self.reasoning_enabled.setToolTip(
            "OpenRouter: sends reasoning.effort or reasoning.max_tokens.\n"
            "DeepSeek: sends thinking={type:enabled} + reasoning_effort.\n"
            "When unchecked, reasoning is explicitly turned off.")
        form.addRow(self.reasoning_enabled)
        self.reasoning_effort = QComboBox()
        self.reasoning_effort.addItems(["minimal", "low", "medium", "high", "xhigh"])
        self._select_combo(self.reasoning_effort, cfg.get("reasoning_effort", "medium"))
        form.addRow("    Effort", self.reasoning_effort)
        self.reasoning_max_tokens = QLineEdit(str(cfg.get("reasoning_max_tokens", 0)))
        self.reasoning_max_tokens.setToolTip("0 = use effort. Non-zero overrides effort.")
        form.addRow("    Max tokens", self.reasoning_max_tokens)
        self.reasoning_exclude = QCheckBox("Exclude reasoning from output")
        self.reasoning_exclude.setChecked(bool(cfg.get("reasoning_exclude", False)))
        form.addRow(self.reasoning_exclude)

        # ── Context & History ─────────────────────────────────
        form.addRow(_section_sep())
        form.addRow(_section_header("Context & History"))

        self.send_previous = QCheckBox("Send previous chapters")
        self.send_previous.setChecked(bool(cfg.get("send_previous", False)))
        form.addRow(self.send_previous)
        self.previous_chapters = QLineEdit(str(cfg.get("previous_chapters", 1)))
        form.addRow("    Chapter count", self.previous_chapters)
        self.send_previous_chunks = QCheckBox("Send previous chunks")
        self.send_previous_chunks.setChecked(bool(cfg.get("send_previous_chunks", False)))
        form.addRow(self.send_previous_chunks)

        self.context_mode = QCheckBox("Context mode")
        self.context_mode.setChecked(bool(cfg.get("context_mode", True)))
        form.addRow(self.context_mode)
        self.notes_mode = QCheckBox("Notes mode")
        self.notes_mode.setChecked(bool(cfg.get("notes_mode", False)))
        form.addRow(self.notes_mode)

        self.context_filter = QCheckBox("Context filter (relevance)")
        self.context_filter.setChecked(bool(cfg.get("context_filter_enabled", False)))
        form.addRow(self.context_filter)
        self.filter_characters = QCheckBox("Filter characters")
        self.filter_characters.setChecked(bool(cfg.get("context_filter_characters", False)))
        form.addRow("    ", self.filter_characters)
        self.filter_places = QCheckBox("Filter places")
        self.filter_places.setChecked(bool(cfg.get("context_filter_places", True)))
        form.addRow("    ", self.filter_places)
        self.filter_terms = QCheckBox("Filter terms")
        self.filter_terms.setChecked(bool(cfg.get("context_filter_terms", True)))
        form.addRow("    ", self.filter_terms)

        # ── Advanced ──────────────────────────────────────────
        form.addRow(_section_sep())
        form.addRow(_section_header("Advanced"))

        self.log_requests = QCheckBox("Log full request to Debug")
        self.log_requests.setChecked(bool(cfg.get("log_requests", True)))
        form.addRow(self.log_requests)

        self.loosen_restrictions = QCheckBox("Loosen restrictions (accept missing closing tag)")
        self.loosen_restrictions.setChecked(bool(cfg.get("loosen_restrictions", True)))
        form.addRow(self.loosen_restrictions)

        self.repair_attribute_blocks = QCheckBox("Repair mangled {#id .class} attribute blocks")
        self.repair_attribute_blocks.setChecked(bool(cfg.get("repair_attribute_blocks", True)))
        form.addRow(self.repair_attribute_blocks)

        self.reject_structural_mismatch = QCheckBox("Reject on ::: fence / {#id} count mismatch")
        self.reject_structural_mismatch.setChecked(bool(cfg.get("reject_structural_mismatch", True)))
        form.addRow(self.reject_structural_mismatch)

        buttons = QHBoxLayout()
        reset = QPushButton("Reset to defaults")
        reset.setObjectName("Ghost")
        reset.clicked.connect(self._reset_defaults)
        buttons.addWidget(reset)
        buttons.addStretch(1)
        save = QPushButton("Save")
        save.clicked.connect(self._save)
        buttons.addWidget(save)
        root.addLayout(buttons)

        self.reasoning_enabled.toggled.connect(self._update_reasoning_state)
        self._rebind_provider()

    def _select_combo(self, combo, data):
        idx = combo.findData(data)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _active_provider(self):
        return PROVIDERS[self.endpoint.currentData()]

    def _rebind_provider(self):
        cfg = self.controller.config
        provider = self._active_provider()
        self.api_key.setText(cfg.get(provider.api_key_config_key, ""))
        self.model.setText(cfg.get(provider.model_config_key, provider.default_model))
        if provider.url_config_key:
            self.url.setEnabled(True)
            self.url.setText(cfg.get(provider.url_config_key, "") or provider.default_base_url)
        else:
            self.url.setEnabled(False)
            self.url.setText(provider.default_base_url)
        is_or = provider.can_fetch_providers
        self.providers.setEnabled(is_or)
        self.providers.setText(", ".join(cfg.get("selected_providers", [])) if is_or else "")
        self._update_fetch_buttons()
        self._update_reasoning_state()

    def _update_reasoning_state(self):
        supported = self._active_provider().has_reasoning
        self.reasoning_enabled.setEnabled(supported)
        on = supported and self.reasoning_enabled.isChecked()
        for widget in (self.reasoning_effort, self.reasoning_max_tokens,
                       self.reasoning_exclude):
            widget.setEnabled(on)

    def _update_fetch_buttons(self):
        provider = self._active_provider()
        self.fetch_model_btn.setText("Fetch models")
        self.fetch_model_btn.setEnabled(provider.can_fetch_models)
        self.fetch_providers_btn.setText("Fetch providers")
        self.fetch_providers_btn.setEnabled(provider.can_fetch_providers)

    def _fetch_models(self):
        provider = self._active_provider()
        if not provider.can_fetch_models:
            return
        self.fetch_model_btn.setEnabled(False)
        self.fetch_providers_btn.setEnabled(False)
        self.fetch_model_btn.setText("Fetching...")
        if provider.key == "openrouter":
            self._fetcher = OpenRouterFetcher("models")
        else:
            base_url = self.url.text().strip() or provider.default_base_url
            self._fetcher = ModelFetcher(
                base_url, self.api_key.text().strip(), provider.display_name)
        self._fetcher.models_fetched.connect(self._on_models_fetched)
        self._fetcher.error_occurred.connect(self._on_fetch_error)
        self._fetcher.start()

    def _on_models_fetched(self, models):
        self._update_fetch_buttons()
        if not models:
            QMessageBox.information(self, "No models", "No models were returned.")
            return
        dialog = ModelPickerDialog(models, self)
        if dialog.exec() == QDialog.Accepted and dialog.selected_id():
            self.model.setText(dialog.selected_id())

    def _fetch_providers(self):
        provider = self._active_provider()
        if not provider.can_fetch_providers:
            return
        model_id = self.model.text().strip()
        if not model_id:
            QMessageBox.information(
                self, "No model", "Enter or fetch a model first.")
            return
        self.fetch_providers_btn.setEnabled(False)
        self.fetch_model_btn.setEnabled(False)
        self.fetch_providers_btn.setText("Fetching...")
        self._fetcher = OpenRouterFetcher("providers", model_id=model_id)
        self._fetcher.provider_details_fetched.connect(self._on_providers_fetched)
        self._fetcher.error_occurred.connect(self._on_fetch_error)
        self._fetcher.start()

    def _on_providers_fetched(self, model_id, details):
        self._update_fetch_buttons()
        current = [p.strip() for p in self.providers.text().split(",") if p.strip()]
        dialog = ProviderPickerDialog(details, current, self)
        if dialog.exec() == QDialog.Accepted:
            self.providers.setText(", ".join(dialog.selected_ids()))

    def _on_fetch_error(self, message):
        self._update_fetch_buttons()
        QMessageBox.warning(self, "Fetch failed", message)

    def _reset_defaults(self):
        confirm = QMessageBox.question(
            self, "Reset settings",
            "Reset tuning and toggles to defaults? Your endpoint, API key, "
            "model and providers are kept.")
        if confirm != QMessageBox.Yes:
            return
        from ..config.config_manager import ConfigManager
        d = ConfigManager().default_config
        self.temperature.setText(str(d["temperature"]))
        self.top_p.setText(str(d["top_p"]))
        self.top_k.setText(str(d["top_k"]))
        self.frequency_penalty.setText(str(d["frequency_penalty"]))
        self.chunk_tokens.setText(str(d["chunk_tokens"]))
        self.max_tokens.setText(str(d["max_tokens"]))
        self.timeout.setText(str(d["timeout"]))
        self.retries.setText(str(d["retries_per_provider"]))
        self.max_concurrent.setText(str(d["max_concurrent_chapters"]))
        self.previous_toc_count.setText(str(d["previous_toc_count"]))
        self.reasoning_enabled.setChecked(d["reasoning_enabled"])
        self._select_combo(self.reasoning_effort, d["reasoning_effort"])
        self.reasoning_max_tokens.setText(str(d["reasoning_max_tokens"]))
        self.reasoning_exclude.setChecked(d["reasoning_exclude"])
        self.send_previous.setChecked(d["send_previous"])
        self.previous_chapters.setText(str(d["previous_chapters"]))
        self.send_previous_chunks.setChecked(d["send_previous_chunks"])
        self.context_mode.setChecked(d["context_mode"])
        self.notes_mode.setChecked(d["notes_mode"])
        self.context_filter.setChecked(d["context_filter_enabled"])
        self.filter_characters.setChecked(d["context_filter_characters"])
        self.filter_places.setChecked(d["context_filter_places"])
        self.filter_terms.setChecked(d["context_filter_terms"])
        self.log_requests.setChecked(d["log_requests"])
        self.loosen_restrictions.setChecked(d["loosen_restrictions"])
        self.repair_attribute_blocks.setChecked(d["repair_attribute_blocks"])
        self.reject_structural_mismatch.setChecked(d["reject_structural_mismatch"])

    def _save(self):
        cfg = dict(self.controller.config)
        provider = self._active_provider()
        cfg["endpoint_type"] = provider.key
        cfg[provider.api_key_config_key] = self.api_key.text().strip()
        cfg[provider.model_config_key] = self.model.text().strip()
        if provider.url_config_key:
            cfg[provider.url_config_key] = self.url.text().strip()
        if provider.can_fetch_providers:
            cfg["selected_providers"] = [p.strip() for p in self.providers.text().split(",") if p.strip()]
        cfg["temperature"] = _to_number(self.temperature.text(), cfg.get("temperature", 0.9))
        cfg["top_p"] = _to_number(self.top_p.text(), cfg.get("top_p", 0.95))
        cfg["top_k"] = _to_number(self.top_k.text(), cfg.get("top_k", 0))
        cfg["frequency_penalty"] = _to_number(self.frequency_penalty.text(), cfg.get("frequency_penalty", 0.0))
        cfg["chunk_tokens"] = _to_number(self.chunk_tokens.text(), cfg.get("chunk_tokens", 7000))
        cfg["max_tokens"] = _to_number(self.max_tokens.text(), cfg.get("max_tokens", 12000))
        cfg["timeout"] = _to_number(self.timeout.text(), cfg.get("timeout", 10.0))
        cfg["retries_per_provider"] = _to_number(self.retries.text(), cfg.get("retries_per_provider", 2))
        cfg["max_concurrent_chapters"] = _to_number(self.max_concurrent.text(), cfg.get("max_concurrent_chapters", 4))
        cfg["previous_toc_count"] = _to_number(self.previous_toc_count.text(), cfg.get("previous_toc_count", 10))
        cfg["reasoning_enabled"] = self.reasoning_enabled.isChecked()
        cfg["reasoning_effort"] = self.reasoning_effort.currentText()
        cfg["reasoning_max_tokens"] = _to_number(self.reasoning_max_tokens.text(), cfg.get("reasoning_max_tokens", 0))
        cfg["reasoning_exclude"] = self.reasoning_exclude.isChecked()
        cfg["send_previous"] = self.send_previous.isChecked()
        cfg["previous_chapters"] = _to_number(self.previous_chapters.text(), cfg.get("previous_chapters", 1))
        cfg["send_previous_chunks"] = self.send_previous_chunks.isChecked()
        cfg["context_mode"] = self.context_mode.isChecked()
        cfg["notes_mode"] = self.notes_mode.isChecked()
        cfg["context_filter_enabled"] = self.context_filter.isChecked()
        cfg["context_filter_characters"] = self.filter_characters.isChecked()
        cfg["context_filter_places"] = self.filter_places.isChecked()
        cfg["context_filter_terms"] = self.filter_terms.isChecked()
        cfg["log_requests"] = self.log_requests.isChecked()
        cfg["loosen_restrictions"] = self.loosen_restrictions.isChecked()
        cfg["repair_attribute_blocks"] = self.repair_attribute_blocks.isChecked()
        cfg["reject_structural_mismatch"] = self.reject_structural_mismatch.isChecked()
        try:
            self.controller.save_config(cfg)
            if self._on_saved is not None:
                self._on_saved(cfg)
        except Exception as e:
            logger.error("Settings save failed: %s", e, exc_info=True)
            QMessageBox.critical(self, "Save failed", str(e))
            return
        QMessageBox.information(
            self, "Saved",
            "Settings saved. The concurrency cap applies immediately; "
            "model/tuning changes apply to newly started translations.")
