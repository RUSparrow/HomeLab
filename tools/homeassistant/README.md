# Home Assistant :8123

Умный дом: игровой ПК (модуль Tuya в PCIe, жмёт кнопку питания) под управлением Claude через MCP.
Конфиг HA — в `data/` (не в git: токены). Ниже то, что настроено руками; на новом сервере повторить.

- **Tailscale Funnel** — контейнер `tailscale` (userspace, сеть хоста не трогает), адрес
  `https://homeassistant.tail360cae.ts.net`. Первый вход — ссылка в `docker logs tailscale`.
- **HTTP за прокси**: `use_x_forwarded_for`, `trusted_proxies: 127.0.0.1`, бан IP после 5 неудачных входов.
  HA хранит это в `data/.storage/http`, YAML после миграции игнорирует.
- **Внешний адрес** (Настройки → Система → Сеть) = адрес Funnel. Без него OAuth для Claude не работает
  («No URL available» на `/.well-known/oauth-protected-resource/api/mcp`).
- **Интеграции**: Tuya (вход QR из Smart Life), Ping (192.168.0.123 — игровой ПК),
  Model Context Protocol Server (только «Device control», требуется админ).
- **Assist → открыт только** `switch.kompiuter` («Компьютер», синонимы ПК / компьютер / игровой компьютер).
- **Коннектор Claude**: `https://homeassistant.tail360cae.ts.net/api/mcp`, OAuth «Use Claude's published identity».
- Токен API для Claude-на-сервере — `HA_TOKEN` в `.env` (см. `.env.example`).

Лампа LEDVANCE (приложение LDV WiFi) к HA не подключается: закрыта от Smart Life, локального ключа нет.

## «Компьютер»: состояние по пингу, нажатие только когда нужно

`configuration.yaml`:

```yaml
# «Компьютер» для голоса и Claude: состояние — по пингу ПК, команда нажимает кнопку питания
# (модуль Tuya жмёт кнопку на каждую смену switch_1), только если ПК не в нужном состоянии
# и кнопку не нажимали последние 2 минуты (ПК ещё грузится/выключается; время нажатия —
# last_triggered скрипта pc_power_press в scripts.yaml, HA помнит его после перезапуска).
template:
  - switch:
      - name: Компьютер
        unique_id: gaming_pc_power
        icon: mdi:desktop-tower
        state: "{{ is_state(\"binary_sensor.192_168_0_123\", \"on\") }}"
        turn_on:
          - condition: template
            value_template: >-
              {{ is_state("binary_sensor.192_168_0_123", "off")
                 and (state_attr("script.pc_power_press", "last_triggered") is none
                      or now() - state_attr("script.pc_power_press", "last_triggered") > timedelta(minutes=2)) }}
          - action: script.pc_power_press
        turn_off:
          - condition: template
            value_template: >-
              {{ is_state("binary_sensor.192_168_0_123", "on")
                 and (state_attr("script.pc_power_press", "last_triggered") is none
                      or now() - state_attr("script.pc_power_press", "last_triggered") > timedelta(minutes=2)) }}
          - action: script.pc_power_press
```

`scripts.yaml`:

```yaml
pc_power_press:
  alias: Нажать кнопку питания ПК
  mode: single
  sequence:
    - action: switch.toggle
      target:
        entity_id: switch.spalnia_pk_socket
```
