"""European Portuguese / English translations and persisted user preferences."""

import locale
import logging
import os
from pathlib import Path
from typing import Optional

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    import tomli as tomllib  # type: ignore[no-redef]

from dashboard.config import default_settings_path

LANGUAGE_PT_PT = "pt-PT"
LANGUAGE_EN = "en"
SUPPORTED_LANGUAGES = (LANGUAGE_PT_PT, LANGUAGE_EN)
DEFAULT_LANGUAGE = LANGUAGE_EN
DEFAULT_NOTIFICATIONS_ENABLED = False

logger = logging.getLogger(__name__)

# key: (pt-PT, en)
_CATALOG: dict[str, tuple[str, str]] = {
    # App shell and footer
    "app_title": ("Terminal de Cripto & Ações", "Crypto & Stocks Terminal"),
    "app_title_upper": ("TERMINAL CRIPTO & AÇÕES", "CRYPTO & STOCKS TERMINAL"),
    "app_subtitle": ("Painel de mercado em direto", "Live market dashboard"),
    "footer_refresh": ("Atualizar", "Refresh"),
    "footer_layout": ("Disposição", "Layout"),
    "footer_watchlist": ("Lista", "Watchlist"),
    "footer_quit": ("Sair", "Quit"),
    "footer_detail": ("Detalhe", "Detail"),
    "footer_close": ("Fechar", "Close"),
    "footer_prev": ("Anterior", "Prev"),
    "footer_next": ("Seguinte", "Next"),
    "footer_period": ("Período", "Period"),
    "footer_filter": ("Filtrar", "Filter"),
    "footer_sort": ("Ordenar", "Sort"),
    "footer_editor": ("Editor", "Editor"),
    "footer_export": ("Exportar", "Export"),
    "footer_palette": ("paleta", "palette"),
    # Command palette
    "cmd_add_asset_title": ("Adicionar ativo", "Add asset"),
    "cmd_add_asset_help": (
        "Abrir o editor da watchlist para adicionar um ativo",
        "Open the watchlist editor to add an asset",
    ),
    "cmd_edit_asset_title": ("Editar ativo", "Edit asset"),
    "cmd_edit_asset_help": (
        "Abrir o editor da watchlist para editar um ativo",
        "Open the watchlist editor to edit an asset",
    ),
    "cmd_remove_asset_title": ("Remover ativo", "Remove asset"),
    "cmd_remove_asset_help": (
        "Abrir o editor da watchlist para remover um ativo",
        "Open the watchlist editor to remove an asset",
    ),
    "cmd_quit_title": ("Sair da aplicação", "Quit the application"),
    "cmd_quit_help": (
        "Sair da aplicação o mais rapidamente possível",
        "Quit the application as soon as possible",
    ),
    "cmd_theme_title": ("Mudar tema", "Change theme"),
    "cmd_theme_help": ("Mudar o tema atual", "Change the current theme"),
    "cmd_hide_help_title": ("Ocultar atalhos e ajuda", "Hide keys and help panel"),
    "cmd_hide_help_help": (
        "Ocultar o painel de atalhos e ajuda dos widgets",
        "Hide the keys and widget help panel",
    ),
    "cmd_show_help_title": ("Mostrar atalhos e ajuda", "Show keys and help panel"),
    "cmd_show_help_help": (
        "Mostrar ajuda do widget focado e resumo dos atalhos",
        "Show help for the focused widget and a summary of available keys",
    ),
    "cmd_minimize_title": ("Minimizar", "Minimize"),
    "cmd_minimize_help": (
        "Minimizar o widget e restaurar o tamanho normal",
        "Minimize the widget and restore to normal size",
    ),
    "cmd_maximize_title": ("Maximizar", "Maximize"),
    "cmd_maximize_help": ("Maximizar o widget focado", "Maximize the focused widget"),
    "cmd_screenshot_title": ("Guardar captura de ecrã", "Save screenshot"),
    "cmd_screenshot_help": (
        "Guardar uma captura SVG do ecrã atual",
        "Save an SVG 'screenshot' of the current screen",
    ),
    "cmd_lang_pt_title": (
        "Idioma: Português (Portugal)",
        "Language: Português (Portugal)",
    ),
    "cmd_lang_pt_help": (
        "Usar português de Portugal",
        "Use European Portuguese",
    ),
    "cmd_lang_en_title": ("Idioma: English", "Language: English"),
    "cmd_lang_en_help": ("Usar inglês", "Use English"),
    "language_changed": (
        "Idioma alterado para Português (Portugal)",
        "Language changed to English",
    ),
    "language_save_failed": (
        "Não foi possível guardar a definição de idioma.",
        "Could not save the language setting.",
    ),
    "cmd_notify_enable_title": ("Ativar notificações", "Enable notifications"),
    "cmd_notify_enable_help": (
        "Ativar notificações de alertas e mercado",
        "Enable alert and market notifications",
    ),
    "cmd_notify_disable_title": (
        "Desativar notificações",
        "Disable notifications",
    ),
    "cmd_notify_disable_help": (
        "Desativar notificações de alertas e mercado",
        "Disable alert and market notifications",
    ),
    "notifications_enabled": (
        "Notificações ativadas",
        "Notifications enabled",
    ),
    "notifications_disabled": (
        "Notificações desativadas",
        "Notifications disabled",
    ),
    "notifications_save_failed": (
        "Não foi possível guardar a definição de notificações.",
        "Could not save the notifications setting.",
    ),
    # Layouts and dashboard sections
    "layout_professional": (
        "Layout de tabela profissional",
        "Professional table layout",
    ),
    "layout_compact": (
        "Layout compacto — todos os cartões num ecrã",
        "Compact layout — all cards on one screen",
    ),
    "layout_icons": ("Layout de cartões com ícones", "Icon cards layout"),
    "section_crypto": ("CRIPTOMOEDAS", "CRYPTOCURRENCIES"),
    "section_stocks": ("AÇÕES · NASDAQ", "STOCKS · NASDAQ"),
    "section_psi20": ("PSI-20 · LISBOA", "PSI-20 · LISBON"),
    "assets_count": ("{count} ativos", "{count} assets"),
    "back_bar": ("← Voltar [Esc]", "← Back [Esc]"),
    "detail_hint": (
        "↑↓ / j k mudar ativo · t período",
        "↑↓ / j k change asset · t period",
    ),
    "watchlist_prefix": ("Lista: {error}", "Watchlist: {error}"),
    "watchlist_reloaded": ("Lista recarregada", "Watchlist reloaded"),
    "no_detail_data": (
        "Sem dados disponíveis para este ativo.",
        "No data available for this asset.",
    ),
    "alerts_toast_title": ("{count} alerta(s)", "{count} alert(s)"),
    "alert_history_title": ("HISTÓRICO DE ALERTAS", "ALERT HISTORY"),
    "alert_history_empty": ("Sem alertas registados", "No alerts recorded"),
    "alert_history_unavailable": (
        "Histórico indisponível — persistência desativada nesta sessão.",
        "History unavailable — persistence is disabled for this session.",
    ),
    "history_hint": ("h fechar · ↑↓ rolar", "h close · ↑↓ scroll"),
    "footer_history": ("Histórico", "History"),
    "clock_syncing": ("A SINCRONIZAR", "SYNCING"),
    "clock_live": ("EM DIRETO", "LIVE"),
    "status_refreshing": (
        "⟳ a atualizar dados de mercado…",
        "⟳ refreshing market data…",
    ),
    "status_idle": (
        "inativo — à espera de dados de mercado",
        "idle — waiting for market data",
    ),
    "status_next_refresh": (
        "⟳ próxima atualização em ",
        "⟳ next refresh in ",
    ),
    "status_last_update": (
        "   ·   última atualização há ",
        "   ·   last update ",
    ),
    "status_ago_suffix": ("", " ago"),
    "status_filter": ("filtro: {query}", "filter: {query}"),
    "status_sort": ("ordem: {sort}", "sort: {sort}"),
    "status_health_prefix": ("dados: ", "data: "),
    "status_health_live": ("{count} direto", "{count} live"),
    "status_health_cached": ("{count} cache", "{count} cached"),
    "status_health_failed_one": ("1 falha", "1 failed"),
    "status_health_failed": ("{count} falhas", "{count} failed"),
    "sort_watchlist": ("lista", "watchlist"),
    "sort_percent": ("variação 24h", "24h change"),
    "sort_signal": ("sinal", "signal"),
    "sort_ticker": ("ticker", "ticker"),
    "filter_placeholder": (
        "Filtrar por ticker ou nome…",
        "Filter by ticker or name…",
    ),
    "filter_empty": (
        "Sem resultados para «{query}»",
        "No results for “{query}”",
    ),
    "empty_watchlist": ("Sem ativos para mostrar", "No assets to show"),
    # Market summary bar
    "summary_up": ("em alta", "up"),
    "summary_down": ("em baixa", "down"),
    "summary_flat_one": ("estável", "flat"),
    "summary_flat": ("estáveis", "flat"),
    "summary_average": ("Média 24h", "24h avg"),
    "summary_best": ("Melhor", "Best"),
    "summary_worst": ("Pior", "Worst"),
    "summary_empty": (
        "Resumo de mercado: à espera de dados",
        "Market summary: waiting for data",
    ),
    # Table, cards and quote status
    "not_available": ("N/D", "N/A"),
    "status_offline": ("offline", "offline"),
    "status_stale": ("antigo", "stale"),
    "status_live": ("direto", "live"),
    "status_cached": ("cache", "cached"),
    "status_tag_offline": (" offline", " offline"),
    "status_tag_stale": (" antigo", " stale"),
    "status_tag_cached": (" cache", " cached"),
    "status_stale_failed": (
        "antigo · falha há {age}",
        "stale · failed {age} ago",
    ),
    "status_failed_compact": ("!{age} {reason}", "!{age} {reason}"),
    "age_minutes": ("{count} min", "{count} min"),
    "age_hours": ("{count} h", "{count} h"),
    "age_days": ("{count} d", "{count} d"),
    "age_short_minutes": ("{count}m", "{count}m"),
    "age_short_hours": ("{count}h", "{count}h"),
    "age_short_days": ("{count}d", "{count}d"),
    "error_timeout": ("tempo esgotado", "timeout"),
    "error_rate_limit": ("limite de pedidos", "rate limit"),
    "error_auth": ("autenticação", "auth"),
    "error_network": ("rede", "network"),
    "error_parse": ("dados inválidos", "invalid data"),
    "error_timeout_short": ("tempo", "timeout"),
    "error_rate_limit_short": ("limite", "limit"),
    "error_auth_short": ("auth", "auth"),
    "error_network_short": ("rede", "network"),
    "error_parse_short": ("dados", "parse"),
    "market_closed": ("FECHADO", "CLOSED"),
    "market_open": ("ABERTO", "OPEN"),
    "market_closes_at": ("fecha às {time}", "closes at {time}"),
    "market_opens_at": ("abre às {time}", "opens at {time}"),
    "market_early_close_suffix": (
        " (fecho antecipado)",
        " (early close)",
    ),
    "market_holiday": ("feriado: {name}", "holiday: {name}"),
    # Market holiday names (keyed by market and holiday id)
    "holiday_us_new_year": ("Ano Novo", "New Year's Day"),
    "holiday_us_mlk_day": ("Dia de MLK", "MLK Day"),
    "holiday_us_washington_birthday": ("Dia de Washington", "Washington's Birthday"),
    "holiday_us_good_friday": ("Sexta-Feira Santa", "Good Friday"),
    "holiday_us_memorial_day": ("Memorial Day", "Memorial Day"),
    "holiday_us_juneteenth": ("Juneteenth", "Juneteenth"),
    "holiday_us_independence": ("Dia da Independência", "Independence Day"),
    "holiday_us_labor_day": ("Labor Day", "Labor Day"),
    "holiday_us_thanksgiving": ("Thanksgiving", "Thanksgiving"),
    "holiday_us_christmas": ("Natal", "Christmas"),
    "holiday_lisbon_new_year": ("Ano Novo", "New Year's Day"),
    "holiday_lisbon_good_friday": ("Sexta-Feira Santa", "Good Friday"),
    "holiday_lisbon_easter_monday": ("Segunda-Feira de Páscoa", "Easter Monday"),
    "holiday_lisbon_freedom_day": ("Dia da Liberdade", "Freedom Day"),
    "holiday_lisbon_labour_day": ("Dia do Trabalhador", "Labour Day"),
    "holiday_lisbon_corpus_christi": ("Corpo de Deus", "Corpus Christi"),
    "holiday_lisbon_portugal_day": ("Dia de Portugal", "Portugal Day"),
    "holiday_lisbon_assumption": ("Assunção", "Assumption"),
    "holiday_lisbon_republic_day": ("Implantação da República", "Republic Day"),
    "holiday_lisbon_all_saints": ("Todos os Santos", "All Saints' Day"),
    "holiday_lisbon_restoration": (
        "Restauração da Independência",
        "Restoration of Independence",
    ),
    "holiday_lisbon_immaculate_conception": (
        "Imaculada Conceição",
        "Immaculate Conception",
    ),
    "holiday_lisbon_christmas": ("Natal", "Christmas"),
    "header_asset": ("ATIVO", "ASSET"),
    "header_price": ("PREÇO", "PRICE"),
    "header_percent": ("24H %", "24H %"),
    "header_signal": ("SINAL", "SIGNAL"),
    "header_rsi": ("RSI", "RSI"),
    "header_ema": ("GAP EMA", "EMA GAP"),
    "header_macd": ("MACD", "MACD"),
    "header_vol": ("VOL", "VOL"),
    "header_spark": ("TENDÊNCIA", "TREND"),
    "header_source": ("FONTE", "SOURCE"),
    "header_updated": ("ATUAL.", "UPDATED"),
    "header_status": ("ESTADO", "STATUS"),
    # Signals
    "signal_buy": ("COMPRA", "BUY"),
    "signal_sell": ("VENDA", "SELL"),
    "signal_hold": ("MANTER", "HOLD"),
    "reason_trend": ("Tendência:{value:+d}", "Trend:{value:+d}"),
    # Detail view
    "detail_kind_crypto": ("CRIPTO", "CRYPTO"),
    "detail_kind_stock": ("AÇÃO", "STOCK"),
    "detail_signal": ("Sinal ", "Signal "),
    "detail_bars": ("{count} barras", "{count} bars"),
    "detail_bars_of": ("{count}/{period} barras", "{count}/{period} bars"),
    "detail_period_label": ("Período {bars}", "Period {bars}"),
    "detail_mode_ohlc": ("OHLC", "OHLC"),
    "detail_mode_close_only": ("só fecho", "close-only"),
    "detail_synthetic_timestamps": ("tempos sintéticos", "synthetic timestamps"),
    "chart_title": ("GRÁFICO", "CHART"),
    "chart_empty": ("(sem barras para o gráfico)", "(no bars for chart)"),
    "zone_oversold": ("sobrevendido", "oversold"),
    "zone_overbought": ("sobrecomprado", "overbought"),
    "zone_neutral": ("neutro", "neutral"),
    "report_title": ("RELATÓRIO DO ATIVO", "ASSET REPORT"),
    "reasons": ("Razões ", "Reasons "),
    "price_session": ("PREÇO & SESSÃO", "PRICE & SESSION"),
    "price": ("Preço", "Price"),
    "indicators": ("INDICADORES", "INDICATORS"),
    "data": ("DADOS", "DATA"),
    "volume_24h": ("Vol. 24h", "24h Vol."),
    "volume_day": ("Vol. dia", "Day Vol."),
    "range_24h": ("Máx/Mín 24h", "24h High/Low"),
    "range_day": ("Máx/Mín dia", "Day High/Low"),
    "range_period_bars": ("Mín/Máx {count}b", "{count}b Min/Max"),
    "macd_signal": ("MACD sinal", "MACD signal"),
    "macd_hist": ("MACD hist", "MACD hist"),
    "bollinger_mid": ("Bollinger méd", "Bollinger mid"),
    "bollinger_upper": ("superior", "upper"),
    "bollinger_lower": ("inferior", "lower"),
    "atr_proxy": ("ATR% (aprox.)", "ATR% (proxy)"),
    "source": ("Fonte", "Source"),
    "state": ("Estado", "Status"),
    "bars": ("Barras", "Bars"),
    "timestamps": ("Tempos", "Timestamps"),
    "timestamps_synthetic": ("sintéticos", "synthetic"),
    "timestamps_real": ("reais", "real"),
    "disclaimer": (
        "não é aconselhamento financeiro",
        "not financial advice",
    ),
    # Alerts and desktop notifications
    "alert_price_above": (
        "{ticker}: preço {price} acima de {threshold}",
        "{ticker}: price {price} above {threshold}",
    ),
    "alert_price_below": (
        "{ticker}: preço {price} abaixo de {threshold}",
        "{ticker}: price {price} below {threshold}",
    ),
    "alert_percent_24h": (
        "{ticker}: {change:+.2f}% em 24h",
        "{ticker}: {change:+.2f}% in 24h",
    ),
    "alert_rsi_overbought": (
        "{ticker}: RSI {rsi:.0f} (sobrecomprado)",
        "{ticker}: RSI {rsi:.0f} (overbought)",
    ),
    "alert_rsi_oversold": (
        "{ticker}: RSI {rsi:.0f} (sobrevendido)",
        "{ticker}: RSI {rsi:.0f} (oversold)",
    ),
    "alert_signal_changed": (
        "{ticker}: sinal mudou para {signal}",
        "{ticker}: signal changed to {signal}",
    ),
    "alert_ema_cross": (
        "{ticker}: EMA 9 cruzou {direction} da EMA 21",
        "{ticker}: EMA 9 crossed {direction} EMA 21",
    ),
    "ema_direction_above": ("acima", "above"),
    "ema_direction_below": ("abaixo", "below"),
    "notify_title": (
        "Painel: {count} alerta(s)",
        "Dashboard: {count} alert(s)",
    ),
    "notify_market_title": (
        "Mercado: {count} alerta(s)",
        "Market: {count} alert(s)",
    ),
    "market_name_us": ("EUA", "US"),
    "market_name_lisbon": ("Lisboa", "Lisbon"),
    "alert_market_open": (
        "{market}: mercado aberto",
        "{market}: market open",
    ),
    "alert_market_close": (
        "{market}: mercado fechado",
        "{market}: market closed",
    ),
    "alert_market_early_close": (
        "{market}: fecho antecipado",
        "{market}: early close",
    ),
    # Backtest CLI
    "bt_warning": (
        "Aviso: o desempenho passado não é preditivo. "
        "Apenas informativo, não é aconselhamento financeiro.",
        "Warning: past performance is not predictive. "
        "Informational only, not financial advice.",
    ),
    "bt_overlap_note": (
        "step_hours < horizon_hours: as janelas futuras sobrepõem-se "
        "e as amostras não são independentes",
        "step_hours < horizon_hours: forward windows overlap and samples "
        "are not independent",
    ),
    "bt_overlap_warning": (
        "Aviso de sobreposição: step_hours ({step:g}) < horizon_hours "
        "({horizon:g}); as janelas futuras sobrepõem-se e as amostras "
        "não são independentes.",
        "Overlap warning: step_hours ({step:g}) < horizon_hours "
        "({horizon:g}); forward windows overlap and samples are not "
        "independent.",
    ),
    "bt_overlap_warning_many": (
        "Aviso de sobreposição: step_hours ({step:g}) < horizon_hours "
        "({horizons}); as janelas futuras sobrepõem-se e as amostras "
        "não são independentes.",
        "Overlap warning: step_hours ({step:g}) < horizon_hours "
        "({horizons}); forward windows overlap and samples are not "
        "independent.",
    ),
    "bt_no_bars": (
        "Sem barras canónicas na base de dados.",
        "No canonical bars found in the database.",
    ),
    "bt_title": ("Desempenho por sinal", "Signal performance"),
    "bt_no_points": (
        "Sem pontos de teste: histórico insuficiente, janela de "
        "aquecimento ou falta de barras de saída.",
        "No test points: insufficient history, warm-up window or "
        "missing exit bars.",
    ),
    "bt_sweep_title": (
        "Varrimento de limiares por ativo (70% na amostra / "
        "30% fora da amostra)",
        "Score threshold sweep per asset "
        "(70% in-sample / 30% out-of-sample)",
    ),
    "bt_col_asset": ("Ativo", "Asset"),
    "bt_col_horizon": ("Horizonte", "Horizon"),
    "bt_col_signal": ("Sinal", "Signal"),
    "bt_col_threshold": ("Limiar", "Threshold"),
    "bt_col_split": ("Amostra", "Split"),
    "bt_col_n": ("N", "N"),
    "bt_col_hit": ("Acerto %", "Hit %"),
    "bt_col_ci": ("IC95 %", "CI95 %"),
    "bt_col_avg": ("Média %", "Avg %"),
    "bt_col_median": ("Mediana %", "Median %"),
    "bt_col_best": ("Melhor %", "Best %"),
    "bt_col_worst": ("Pior %", "Worst %"),
    "bt_col_mae": ("MAE %", "MAE %"),
    "bt_split_in": ("na amostra", "in-sample"),
    "bt_split_out": ("fora da amostra", "out-of-sample"),
    "bt_json_warning": (
        "o desempenho passado não é preditivo",
        "past performance is not predictive",
    ),
    "bt_desc": (
        "Backtest offline de sinais sobre barras SQLite canónicas "
        "(sem rede, exceto com --backfill).",
        "Offline signal backtest over canonical SQLite bars "
        "(no network unless --backfill is given).",
    ),
    "bt_help_db": (
        "Base de dados SQLite do histórico (predefinição: history.db do estado)",
        "SQLite history database (default: state history.db)",
    ),
    "bt_help_asset": (
        "Filtrar ativos por chave (sem distinguir maiúsculas); repetível",
        "Filter assets by key (case-insensitive); repeatable",
    ),
    "bt_help_since": (
        "Data UTC inicial (inclusive) dos pontos de teste",
        "Inclusive UTC start date for test points",
    ),
    "bt_help_until": (
        "Data UTC final (inclusive) para barras e pontos de teste",
        "Inclusive UTC end date for bars and test points",
    ),
    "bt_help_step": (
        "Horas entre pontos de teste (predefinição: 24)",
        "Hours between test points (default: 24)",
    ),
    "bt_help_horizon": (
        "Horizonte futuro em horas de relógio (predefinição: 24)",
        "Wall-clock forward horizon in hours (default: 24)",
    ),
    "bt_help_horizons": (
        "Horizontes futuros separados por vírgulas (máx. 5, até 8760 h; "
        "ordenados e únicos)",
        "Comma-separated forward horizons (max 5, up to 8760 h; sorted "
        "and unique)",
    ),
    "bt_help_format": (
        "Formato de saída (predefinição: text)",
        "Output format (default: text)",
    ),
    "bt_help_thresholds": (
        "Limiares positivos de pontuação separados por vírgulas",
        "Comma-separated positive score thresholds for the sweep",
    ),
    "bt_help_flat": (
        "Banda neutra = M * ATR14%% (predefinição: 0.25, "
        "alternativa 0.25%%)",
        "Flat band = M * ATR14%% (default: 0.25, fallback 0.25%%)",
    ),
    "bt_help_backfill": (
        "Obter histórico para a base de dados uma vez antes de executar",
        "Opt-in one-time history fetch into the DB before running",
    ),
    "bt_err_date": (
        "data inválida {value!r}; use AAAA-MM-DD",
        "invalid date {value!r}; use YYYY-MM-DD",
    ),
    "bt_err_thresholds_empty": (
        "os limiares de pontuação não podem estar vazios",
        "score thresholds must not be empty",
    ),
    "bt_err_threshold_invalid": (
        "limiar de pontuação inválido {value!r}",
        "invalid score threshold {value!r}",
    ),
    "bt_err_threshold_positive": (
        "os limiares de pontuação têm de ser inteiros positivos",
        "score thresholds must be positive integers",
    ),
    "bt_err_step": ("--step-hours tem de ser > 0", "--step-hours must be > 0"),
    "bt_err_horizon": (
        "--horizon-hours tem de ser finito e > 0",
        "--horizon-hours must be finite and > 0",
    ),
    "bt_err_horizon_invalid": (
        "horizonte inválido {value!r}",
        "invalid horizon {value!r}",
    ),
    "bt_err_horizon_positive": (
        "os horizontes têm de ser finitos e > 0",
        "horizons must be finite and > 0",
    ),
    "bt_err_horizon_max": (
        "os horizontes não podem exceder {max:g} h",
        "horizons must not exceed {max:g} h",
    ),
    "bt_err_horizons_empty": (
        "a lista de horizontes não pode estar vazia",
        "horizons must not be empty",
    ),
    "bt_err_horizons_count": (
        "no máximo {max} horizontes",
        "at most {max} horizons are allowed",
    ),
    "bt_err_horizons_duplicate": (
        "os horizontes não podem repetir-se",
        "horizons must be unique",
    ),
    "bt_err_horizons_unsorted": (
        "os horizontes têm de estar por ordem crescente",
        "horizons must be sorted in ascending order",
    ),
    "bt_err_horizons_conflict": (
        "use --horizon-hours ou --horizons-hours, não ambos",
        "use either --horizon-hours or --horizons-hours, not both",
    ),
    "bt_err_flat": (
        "--flat-atr-multiple tem de ser >= 0",
        "--flat-atr-multiple must be >= 0",
    ),
    "bt_err_since_until": (
        "--since não pode ser posterior a --until",
        "--since must not be after --until",
    ),
    "bt_err_backfill": ("Falha ao obter histórico: {error}", "Backfill failed: {error}"),
    "bt_backfilled": (
        "{key}: {count} barras obtidas",
        "Backfilled {key}: {count} bars",
    ),
    "bt_db_not_found": (
        "Base de dados de histórico não encontrada: {path}",
        "History database not found: {path}",
    ),
    "bt_db_unreadable": (
        "Não foi possível ler a base de dados de histórico {path}: {error}",
        "Cannot read history database {path}: {error}",
    ),
    "bt_overlap_stderr": (
        "Aviso de sobreposição: {note}",
        "Overlap warning: {note}",
    ),
    # Watchlist validation
    "wl_read_error": (
        "não foi possível ler a lista {path}: {error}",
        "cannot read watchlist {path}: {error}",
    ),
    "wl_invalid": (
        "lista inválida {path}: {error}",
        "invalid watchlist {path}: {error}",
    ),
    "wl_must_be_string": ("{label} tem de ser texto", "{label} must be a string"),
    "wl_required_non_empty": (
        "{label} é obrigatório e não pode estar vazio",
        "{label} is required and cannot be empty",
    ),
    "wl_invalid_whitespace": (
        "{label} contém espaços inválidos ou caracteres de controlo",
        "{label} contains invalid whitespace or control characters",
    ),
    "wl_ticker_format": (
        "{label} tem de corresponder a {pattern} (máximo {max} caracteres)",
        "{label} must match {pattern} (max {max} characters)",
    ),
    "wl_cannot_be_empty": (
        "{label} não pode estar vazio",
        "{label} cannot be empty",
    ),
    "wl_no_control_chars": (
        "{label} não pode conter caracteres de controlo nem quebras de linha",
        "{label} cannot contain control characters or newlines",
    ),
    "wl_max_chars": (
        "{label} não pode exceder {max} caracteres",
        "{label} cannot exceed {max} characters",
    ),
    "wl_must_be_number": ("{label} tem de ser um número", "{label} must be a number"),
    "wl_must_be_finite": ("{label} tem de ser finito", "{label} must be finite"),
    "wl_positive": (
        "{label} tem de ser maior do que zero",
        "{label} must be greater than zero",
    ),
    "wl_min": (
        "{label} tem de ser pelo menos {minimum:g}",
        "{label} must be at least {minimum:g}",
    ),
    "wl_max": (
        "{label} tem de ser no máximo {maximum:g}",
        "{label} must be at most {maximum:g}",
    ),
    "wl_bool": (
        "{label} tem de ser verdadeiro ou falso",
        "{label} must be true or false",
    ),
    "wl_unknown_fields": (
        "{label} tem campos desconhecidos: {fields}",
        "{label} has unknown field(s): {fields}",
    ),
    "wl_array_of_tables": (
        "{table} tem de ser uma matriz de tabelas",
        "{table} must be an array of tables",
    ),
    "wl_must_be_table": ("{label} tem de ser uma tabela", "{label} must be a table"),
    "wl_required": ("{label}.{required} é obrigatório", "{label}.{required} is required"),
    "wl_duplicate_asset": (
        "chave de ativo duplicada (sem distinguir maiúsculas): {key}",
        "duplicate asset key (case-insensitive): {key}",
    ),
    "wl_alerts_table": ("alerts tem de ser uma tabela", "alerts must be a table"),
    "wl_cooldown_integer": (
        "{label}.cooldown_minutes tem de ser um número inteiro",
        "{label}.cooldown_minutes must be a whole number",
    ),
    "wl_rsi_order": (
        "{label}.rsi_high tem de ser maior do que {label}.rsi_low",
        "{label}.rsi_high must be greater than {label}.rsi_low",
    ),
    "wl_alerts_asset_array": (
        "alerts.asset tem de ser uma matriz de tabelas",
        "alerts.asset must be an array of tables",
    ),
    "wl_asset_non_empty": (
        "{label}.asset tem de ser texto não vazio",
        "{label}.asset must be a non-empty string",
    ),
    "wl_unknown_alert_asset": (
        "{label}.asset não corresponde a nenhum ativo da lista: {asset}",
        "{label}.asset does not match any watchlist asset: {asset}",
    ),
    "wl_duplicate_alert_rule": (
        "regra duplicada em alerts.asset para {asset}",
        "duplicate alert rule in alerts.asset for {asset}",
    ),
    "wl_price_order": (
        "{label}.price_below tem de ser menor do que price_above",
        "{label}.price_below must be less than price_above",
    ),
    "wl_empty": (
        "a lista tem de conter pelo menos uma criptomoeda ou ação",
        "watchlist must contain at least one crypto or stock asset",
    ),
    "wl_invalid_kind": (
        "tipo de ativo inválido: {kind}",
        "invalid asset kind: {kind}",
    ),
    "wl_asset_missing": (
        "ativo não encontrado: {key}",
        "asset not found: {key}",
    ),
    "wl_last_asset": (
        "não é possível remover o último ativo da watchlist",
        "cannot remove the last asset from the watchlist",
    ),
    "wl_write_validation_error": (
        "a watchlist gerada não é válida: {error}",
        "generated watchlist is not valid: {error}",
    ),
    "wl_save_error": (
        "não foi possível guardar a watchlist: {error}",
        "could not save the watchlist: {error}",
    ),
    "wl_editor_title": ("Editor da watchlist", "Watchlist editor"),
    "wl_editor_note": (
        "Comentários e formatação do ficheiro não são mantidos; é guardada uma cópia .bak.",
        "File comments and layout are not kept; a .bak copy is saved.",
    ),
    "wl_editor_existing": ("Ativo", "Asset"),
    "wl_editor_new": ("Novo ativo", "New asset"),
    "wl_editor_kind": ("Tipo", "Kind"),
    "wl_kind_crypto": ("Cripto", "Crypto"),
    "wl_kind_stock": ("Ação EUA", "US stock"),
    "wl_kind_psi20": ("PSI-20", "PSI-20"),
    "wl_editor_key": ("Chave / ID", "Key / ID"),
    "wl_editor_ticker": ("Ticker (cripto)", "Ticker (crypto)"),
    "wl_editor_ticker_auto": ("automático", "automatic"),
    "wl_editor_name": ("Nome (opcional)", "Name (optional)"),
    "wl_editor_key_placeholder": (
        "ex.: bitcoin ou NVDA",
        "e.g. bitcoin or NVDA",
    ),
    "wl_editor_name_placeholder": ("opcional", "optional"),
    "wl_editor_add": ("Adicionar", "Add"),
    "wl_editor_update": ("Guardar", "Save"),
    "wl_editor_remove": ("Remover", "Remove"),
    "wl_editor_close": ("Fechar", "Close"),
    "wl_editor_select_asset": (
        "selecione um ativo existente",
        "select an existing asset",
    ),
    "wl_preview_group_crypto": ("CRIPTO", "CRYPTO"),
    "wl_preview_group_stock": ("AÇÕES", "STOCKS"),
    "wl_preview_group_psi20": ("PSI-20", "PSI-20"),
    "wl_preview_new": (
        "Novo: {group} · {ticker} · {name}",
        "New: {group} · {ticker} · {name}",
    ),
    "wl_preview_edit": (
        "Editar: {group} · {ticker} · {name}",
        "Edit: {group} · {ticker} · {name}",
    ),
    "wl_preview_remove": (
        "Remover: {group} · {ticker} · {name}",
        "Remove: {group} · {ticker} · {name}",
    ),
    "wl_preview_counts": (
        "Ao guardar: {crypto} · {stocks} · {psi20}",
        "After saving: {crypto} · {stocks} · {psi20}",
    ),
    "wl_preview_count_crypto": ("{count} cripto", "{count} crypto"),
    "wl_preview_count_stock_one": ("1 ação", "1 stock"),
    "wl_preview_count_stock": ("{count} ações", "{count} stocks"),
    "wl_preview_count_psi20": ("{count} PSI-20", "{count} PSI-20"),
    "wl_preview_remove_rule_one": ("1 regra de alerta", "1 alert rule"),
    "wl_preview_remove_rules": (
        "{count} regras de alerta",
        "{count} alert rules",
    ),
    "wl_editor_saved": (
        "Watchlist guardada em {path}; cópia anterior em {backup}. Comentários não são mantidos.",
        "Watchlist saved to {path}; previous copy at {backup}. Comments are not kept.",
    ),
    "wl_editor_saved_new": (
        "Watchlist guardada em {path}. Comentários não são mantidos.",
        "Watchlist saved to {path}. Comments are not kept.",
    ),
    "wl_editor_read_only_title": (
        "Editor em modo de leitura",
        "Editor in read-only mode",
    ),
    "wl_editor_read_only": (
        "o watchlist.toml existe mas não é válido; corrija o ficheiro e use Recarregar (F5). Nada será gravado até lá.",
        "watchlist.toml exists but is invalid; fix the file and use Reload (F5). Nothing will be saved until then.",
    ),
    "wl_editor_reload": ("Recarregar (F5)", "Reload (F5)"),
    "wl_invalid_file_refused": (
        "não é possível gravar sobre watchlist.toml inválido: {error}",
        "cannot save over invalid watchlist.toml: {error}",
    ),
    "wl_roundtrip_mismatch": (
        "a watchlist gerada não corresponde ao modelo; nada foi gravado",
        "generated watchlist does not match the model; nothing was written",
    ),
    "wl_confirm_remove_title": ("Confirmar remoção", "Confirm removal"),
    "wl_confirm_remove_body": (
        "Remover {ticker} · {name} ({key}) da watchlist?",
        "Remove {ticker} · {name} ({key}) from the watchlist?",
    ),
    "wl_confirm_remove_yes": ("Remover", "Remove"),
    "wl_confirm_remove_cancel": ("Cancelar", "Cancel"),
    "export_saved": (
        "Snapshot exportado: {csv_path} e {json_path}",
        "Snapshot exported: {csv_path} and {json_path}",
    ),
    "export_failed": (
        "não foi possível exportar o snapshot: {error}",
        "could not export the snapshot: {error}",
    ),
}


def _normalize_language(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower().replace("_", "-")
    if normalized == "pt" or normalized.startswith("pt-"):
        return LANGUAGE_PT_PT
    if normalized == "en" or normalized.startswith("en-"):
        return LANGUAGE_EN
    return None


def detect_system_language(env: Optional[dict[str, str]] = None) -> str:
    """Map the system locale to PT-PT (pt*) or English (everything else)."""
    values = os.environ if env is None else env
    for name in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        raw = values.get(name, "").strip()
        if not raw:
            continue
        language = _normalize_language(raw.split(":", 1)[0].split(".", 1)[0])
        return language if language is not None else LANGUAGE_EN
    try:
        current = locale.getlocale()[0] or ""
    except (ValueError, TypeError):
        current = ""
    return _normalize_language(current) or DEFAULT_LANGUAGE


def get_language() -> str:
    return _language


def set_language(language: str) -> str:
    normalized = _normalize_language(language)
    global _language
    if normalized is None:
        normalized = DEFAULT_LANGUAGE
    _language = normalized
    return _language


def _read_settings(path: Optional[Path] = None) -> dict:
    """Read settings.toml, ignoring unreadable or invalid files."""
    settings_path = Path(path) if path is not None else default_settings_path()
    if not settings_path.exists():
        return {}
    try:
        data = tomllib.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        logger.warning("Ignoring unreadable settings %s: %s", settings_path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def _write_settings(data: dict, path: Optional[Path] = None) -> bool:
    """Write known settings keys, preserving the other preference."""
    settings_path = Path(path) if path is not None else default_settings_path()
    lines: list[str] = []
    language = _normalize_language(data.get("language"))
    if language is not None:
        lines.append(f'language = "{language}"')
    enabled = data.get("notifications_enabled")
    if isinstance(enabled, bool):
        lines.append(f"notifications_enabled = {str(enabled).lower()}")
    try:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(
            "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
        )
    except OSError as exc:
        logger.warning("Could not write settings %s: %s", settings_path, exc)
        return False
    return True


def load_saved_language(path: Optional[Path] = None) -> Optional[str]:
    """Read the manual language choice from settings.toml, ignoring bad data."""
    return _normalize_language(_read_settings(path).get("language"))


def save_language(language: str, path: Optional[Path] = None) -> bool:
    """Persist the manual language choice, returning True when written."""
    normalized = _normalize_language(language)
    if normalized is None:
        return False
    data = _read_settings(path)
    data["language"] = normalized
    return _write_settings(data, path)


def load_notifications_enabled(path: Optional[Path] = None) -> bool:
    """Notifications are disabled by default unless explicitly enabled."""
    value = _read_settings(path).get("notifications_enabled")
    return value if isinstance(value, bool) else DEFAULT_NOTIFICATIONS_ENABLED


def save_notifications_enabled(enabled: bool, path: Optional[Path] = None) -> bool:
    """Persist the notifications toggle, keeping the language preference."""
    if not isinstance(enabled, bool):
        return False
    data = _read_settings(path)
    data["notifications_enabled"] = enabled
    return _write_settings(data, path)


def configure_language(path: Optional[Path] = None) -> str:
    """Apply manual override when present, otherwise the system locale."""
    saved = load_saved_language(path)
    return set_language(saved if saved is not None else detect_system_language())


def translate(_key: str, **values: object) -> str:
    entry = _CATALOG.get(_key)
    if entry is None:
        text = _key
    elif _language == LANGUAGE_PT_PT:
        text = entry[0]
    else:
        text = entry[1]
    if values:
        return text.format(**values)
    return text


t = translate
_language = detect_system_language()


ERROR_REASON_KEYS = ("timeout", "rate_limit", "auth", "network", "parse")


def error_reason_key(error: Optional[str]) -> Optional[str]:
    """Map a technical error string to a short reason key, or None."""
    if not error:
        return None
    text = str(error).strip().lower()
    if text in ERROR_REASON_KEYS:
        return text
    if "timeout" in text or "timed out" in text:
        return "timeout"
    if "429" in text or "rate limit" in text or "rate_limit" in text:
        return "rate_limit"
    if "401" in text or "unauthor" in text or "auth" in text:
        return "auth"
    if (
        "parse" in text
        or "json" in text
        or "invalid" in text
        or "no price" in text
        or "no data" in text
    ):
        return "parse"
    return "network"


def error_reason_label(error: Optional[str], *, compact: bool = False) -> str:
    """Return the localized short reason for a quote error, or an empty string."""
    key = error_reason_key(error)
    if key is None:
        return ""
    suffix = "_short" if compact else ""
    return t(f"error_{key}{suffix}")


def signal_label(label: str) -> str:
    """Translate canonical stored signal labels for display only."""
    mapping = {
        "COMPRA": "signal_buy",
        "VENDA": "signal_sell",
        "MANTER": "signal_hold",
    }
    key = mapping.get(label)
    return t(key) if key is not None else label
