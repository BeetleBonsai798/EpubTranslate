"""Global settings: configure the active provider, model, and core tuning."""

import logging

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QVBoxLayout, QWidget,
)

from ..providers import PROVIDERS

logger = logging.getLogger(__name__)


def _to_number(text, fallback):
    try:
        return type(fallback)(text)
    except (TypeError, ValueError):
        return fallback


class SettingsView(QWidget):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        cfg = controller.config

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)

        title = QLabel("Settings")
        title.setObjectName("H1")
        root.addWidget(title)

        form = QFormLayout()
        form.setSpacing(12)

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
        form.addRow("Model", self.model)
        self.providers = QLineEdit()
        form.addRow("Providers (csv)", self.providers)

        self.temperature = QLineEdit(str(cfg.get("temperature", 0.9)))
        form.addRow("Temperature", self.temperature)
        self.chunk_tokens = QLineEdit(str(cfg.get("chunk_tokens", 7000)))
        form.addRow("Chunk tokens", self.chunk_tokens)
        self.max_tokens = QLineEdit(str(cfg.get("max_tokens", 12000)))
        form.addRow("Max tokens", self.max_tokens)
        self.max_concurrent = QLineEdit(str(cfg.get("max_concurrent_chapters", 4)))
        form.addRow("Max concurrent chapters", self.max_concurrent)

        self.context_mode = QCheckBox()
        self.context_mode.setChecked(bool(cfg.get("context_mode", True)))
        form.addRow("Context mode", self.context_mode)
        self.notes_mode = QCheckBox()
        self.notes_mode.setChecked(bool(cfg.get("notes_mode", False)))
        form.addRow("Notes mode", self.notes_mode)

        self.context_filter = QCheckBox()
        self.context_filter.setChecked(bool(cfg.get("context_filter_enabled", False)))
        form.addRow("Context filter (relevance)", self.context_filter)
        self.filter_characters = QCheckBox()
        self.filter_characters.setChecked(bool(cfg.get("context_filter_characters", False)))
        form.addRow("• filter characters", self.filter_characters)
        self.filter_places = QCheckBox()
        self.filter_places.setChecked(bool(cfg.get("context_filter_places", True)))
        form.addRow("• filter places", self.filter_places)
        self.filter_terms = QCheckBox()
        self.filter_terms.setChecked(bool(cfg.get("context_filter_terms", True)))
        form.addRow("• filter terms", self.filter_terms)

        root.addLayout(form)

        save = QPushButton("Save")
        save.clicked.connect(self._save)
        root.addWidget(save)
        root.addStretch(1)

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
        cfg["chunk_tokens"] = _to_number(self.chunk_tokens.text(), cfg.get("chunk_tokens", 7000))
        cfg["max_tokens"] = _to_number(self.max_tokens.text(), cfg.get("max_tokens", 12000))
        cfg["max_concurrent_chapters"] = _to_number(self.max_concurrent.text(), cfg.get("max_concurrent_chapters", 4))
        cfg["context_mode"] = self.context_mode.isChecked()
        cfg["notes_mode"] = self.notes_mode.isChecked()
        cfg["context_filter_enabled"] = self.context_filter.isChecked()
        cfg["context_filter_characters"] = self.filter_characters.isChecked()
        cfg["context_filter_places"] = self.filter_places.isChecked()
        cfg["context_filter_terms"] = self.filter_terms.isChecked()
        try:
            self.controller.save_config(cfg)
        except Exception as e:
            logger.error("Settings save failed: %s", e, exc_info=True)
            QMessageBox.critical(self, "Save failed", str(e))
            return
        QMessageBox.information(self, "Saved", "Settings saved. Restart translations to apply.")
