<!-- readme:header-start -->
<!-- ha-marketplace:exclude-start -->
<p align="center">
  <img src="https://capsule-render.vercel.app/api?type=waving&color=03a9f4&height=200&section=header&text=Foodsharing&fontSize=44&fontColor=ffffff&fontAlignY=40&desc=Homeassistant%20Integration%20for%20foodsharing.de&descAlignY=68&descSize=18" alt="Foodsharing Banner" width="100%">
</p>
<!-- ha-marketplace:exclude-end -->

# Foodsharing

<!-- ha-marketplace:exclude-start -->
[![CI](https://github.com/FaserF/ha-foodsharing/actions/workflows/ci.yml/badge.svg)](https://github.com/FaserF/ha-foodsharing/actions/workflows/ci.yml)
[![Downloads (Current release)](https://img.shields.io/github/downloads/FaserF/ha-foodsharing/latest/foodsharing.zip?label=Downloads%20(Current%20release)&style=flat-square)](https://github.com/FaserF/ha-foodsharing/releases)
[![GitHub Release](https://img.shields.io/github/v/release/FaserF/ha-foodsharing?style=flat-square)](https://github.com/FaserF/ha-foodsharing/releases)
[![License](https://img.shields.io/github/license/FaserF/ha-foodsharing.svg?style=flat-square)](LICENSE)
[![Home Assistant Marketplace (fka HACS)](https://img.shields.io/badge/HA-Marketplace-blue.svg?style=flat-square)](https://my.home-assistant.io/redirect/marketplace_repository/?repository=FaserF/ha-foodsharing&category=integration)
[![Add to Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=foodsharing)
[![Documentation](https://img.shields.io/badge/docs-Astro_Starlight-blue.svg?style=flat-square)](https://faserf.github.io/ha-foodsharing/)
<!-- ha-marketplace:exclude-end -->

Homeassistant Integration for foodsharing.de

## 🧭 Quick Links

| | | | |
| :--- | :--- | :--- | :--- |
| [📖 Docs](https://faserf.github.io/ha-foodsharing/) | [✨ Features](#-features) | [📦 Installation](#-installation) | [🐛 Issues](https://github.com/FaserF/ha-foodsharing/issues) |
| [🏠 All HA Projects](https://fabiseitz.de/ha) | [🤝 Contributing](#-contributing) | [❤️ Support](#-support-this-project) | [📄 License](#-license) |
<!-- readme:header-end -->

<!-- readme:docs-start -->
## 📖 Website, Live Demo & Documentation

> Explore the website & interactive documentation at **[https://faserf.github.io/ha-foodsharing/](https://faserf.github.io/ha-foodsharing/)** — featuring full-text search, dark/light mode, configuration guides, and FAQ.

[🛡️ Security](https://faserf.github.io/ha-foodsharing/security/)
<!-- readme:docs-end -->

<!-- readme:auto-start -->

## 🏗️ Architecture Overview

Homeassistant Integration for foodsharing.de (`v2026.8.1-dev0`)

- **Type:** `ha-integration`
- **Repository:** `https://github.com/FaserF/ha-foodsharing`
- **HA Domain:** `foodsharing` (`cloud_polling`)
- **Detected CLI Flags:** 3 option(s)

## 📋 Prerequisites

- Home Assistant `2025.1.0+`
- HACS / Home Assistant Marketplace (recommended) or manual copy

## 🚀 Quickstart

1. Install via **Home Assistant Marketplace (fka HACS)** or copy `custom_components/foodsharing` into your HA `/config/custom_components/`.
2. Restart Home Assistant.
3. Go to **Settings → Devices & Services → Add Integration** and select **Foodsharing**.

## ⚙️ Configuration

| Key | Scope | Type | Description |
| :--- | :--- | :--- | :--- |
| `email` | `config:user, options:init` | `string/auto` | Email address from your Foodsharing account |
| `password` | `config:user, config:reauth_confirm, options:init` | `string/auto` | Password from your Foodsharing account |
| `location` | `config:user, config:extra_location, options:init, options:extra_location_option` | `string/auto` | Location and radius |
| `distance` | `config:user, options:init` | `string/auto` | Search radius in km |
| `keywords` | `config:user, options:init` | `string/auto` | Search keywords (comma-separated, optional) |
| `scan_interval` | `config:user, options:init` | `string/auto` | Scan interval in minutes |
| `use_beta_api` | `config:user, options:init` | `string/auto` | Use Beta API (beta.foodsharing.de) |
| `domain` | `config:user, options:init` | `string/auto` | Domain |
| `code` | `config:totp, options:totp` | `string/auto` | 6-digit TOTP Code |
| `add_another` | `config:add_location, options:manage_locations` | `string/auto` | Add another location |
| `remove_locations` | `config:add_location, options:manage_locations` | `string/auto` | Select locations to remove |
| `privacy_accepted` | `config:privacy` | `string/auto` | I understand and accept this data processing |
| `sentinel_issues_opt_in` | `config:privacy` | `string/auto` | Optional: Share redacted error & diagnostic reports via HA Sentinel |
| `sentinel_analytics_opt_in` | `config:privacy` | `string/auto` | Optional: Share anonymous usage counters via HA Sentinel |

## 🔌 Services & Endpoints

**Home Assistant Services:** `foodsharing.close_basket`, `foodsharing.request_basket`

## 🔗 Automatic FaserF Ecosystem Connectors

| Connector | Protocol | Integration |
| :--- | :--- | :--- |
| **Home Assistant Supervisor / Core** | `native` | Standardized `faserf-ha-templates` / `faserf-addon-sdk` lifecycle & repairs |

## 🛠️ Troubleshooting

- `2fa_required`: Authentication requires a second factor (2FA)
- `account_not_activated`: This Foodsharing account is not activated yet. Please confirm the activation email first.
- `cannot_connect`: Cannot connect
- `invalid_auth`: Invalid authentication credentials
- `invalid_totp`: Invalid TOTP code
- `invalid_url`: Invalid URL format.
- `no_results`: No matching results found. Please adjust your search.
- `privacy_required`: Please confirm the data processing notice to continue.
- `rate_limited`: Too many login attempts. Please wait a few minutes and try again.
- `timeout`: Connection timed out. Please try again.
- `unknown`: Unknown error

<!-- readme:auto-end -->

<!-- readme:install-start -->
<!-- ha-marketplace:exclude-start -->
## 📦 Installation

### Home Assistant Marketplace (fka HACS) (Recommended)

1. Open **Home Assistant Marketplace** (or **HACS**) in Home Assistant.
2. Search for **ha-foodsharing** (or add `https://github.com/FaserF/ha-foodsharing` as a custom repository).
3. Download the integration and restart Home Assistant.
4. Add the integration via **Settings → Devices & Services → Add Integration** (`foodsharing`).

> 💡 **Browse all FaserF Home Assistant integrations & add-ons:** [https://fabiseitz.de/ha](https://fabiseitz.de/ha)

<!-- ha-marketplace:exclude-end -->
<!-- readme:install-end -->

<!-- readme:support-start -->
## ❤️ Support This Project

> I maintain this project in my **free time** — bug hunting, new features, and testing on real hardware. Every donation helps keep open-source projects independent and 100% free.

<div align="center">

[![GitHub Sponsors](https://img.shields.io/badge/Sponsor%20on-GitHub-%23EA4AAA?style=for-the-badge&logo=github-sponsors&logoColor=white)](https://github.com/sponsors/FaserF)&nbsp;&nbsp;
[![PayPal](https://img.shields.io/badge/Donate%20via-PayPal-%2300457C?style=for-the-badge&logo=paypal&logoColor=white)](https://paypal.me/FaserF)

</div>

More sponsorship options: [https://github.com/sponsors/FaserF](https://github.com/sponsors/FaserF)
<!-- readme:support-end -->

<!-- readme:footer-start -->
## 🤖 Autonomous Agent Commands

Interact with `faserf-hermes-agent[bot]` in issues and pull requests:

- `@faserf-hermes-agent review` — Request an on-demand automated code review.
- `@faserf-hermes-agent resolve` — Request autonomous investigation and bugfix PR generation.
- `@faserf-hermes-agent help` — Display supported commands and capabilities.

## 🤝 Contributing

Contributions, issues, and feature requests are welcome via the [issues page](https://github.com/FaserF/ha-foodsharing/issues).

## 📄 License

Distributed under the [MIT License](LICENSE).
<!-- readme:footer-end -->
