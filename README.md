# Homelab Proxmox & Docker Monitor — Home Assistant Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![Validate](https://github.com/jcardamu/ha-homelab-monitor/actions/workflows/validate.yml/badge.svg)](https://github.com/jcardamu/ha-homelab-monitor/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Integración personalizada 100% asíncrona (`aiohttp` + `DataUpdateCoordinator`) para conectar el **Sistema Integral de Monitorización de Servidor, Docker y Proxmox VE** con **Home Assistant**, configurable completamente desde la interfaz gráfica (**Config Flow + Options Flow**) y lista para **HACS / Home Assistant Marketplace**.

---

## Características Principales

- **100% Configurable desde la UI:** añade tu servidor desde *Ajustes → Dispositivos y servicios → Añadir integración*, con validación de conexión, soporte SSL autofirmado, intervalo de refresco configurable y **re-autenticación automática** si rotas tu API Key.
- **Jerarquía limpia de Dispositivos (`DeviceInfo` + `via_device`):**
  1. **Host / Servidor Físico:** CPU total, load average, RAM usada/disponible, Swap, temperaturas reales (CPU, placa, NVMe/SATA), ventiladores (RPM), discos, tráfico de red RX/TX, Disk I/O, alertas activas y botón de refresco.
  2. **Nodos Proxmox VE:** CPU, RAM, load, uptime, conectividad online y uso de cada almacenamiento (`local`, `LVM`, `ZFS`).
  3. **VMs (QEMU) y Contenedores LXC:** estado en ejecución (`binary_sensor`), CPU, RAM, disco, uptime, IPs y botones de control (`Iniciar`, `Reiniciar`, `Apagar`).
  4. **Contenedores Docker:** estado en ejecución (`binary_sensor`), alerta de salud/crash-loop (`binary_sensor`), CPU, RAM y botones (`Iniciar`, `Reiniciar`, `Detener`) respetando contenedores protegidos.
- **Protección de la base de datos Recorder:** las métricas más granulares (CPU por cada núcleo individual, load 5m/15m, frecuencia, red por VM/LXC) vienen **deshabilitadas por defecto** (`entity_registry_enabled_default=False`) y puedes activar solo las que necesites.
- **Eventos nativos en Home Assistant:** dispara `homelab_monitor_alert_triggered` y `homelab_monitor_alert_resolved` para crear notificaciones móviles automáticas en 2 clics.
- **Servicios personalizados (`services.yaml`):** `homelab_monitor.refresh_telemetry`, `homelab_monitor.docker_action`, `homelab_monitor.proxmox_action` y `homelab_monitor.wake_on_lan`.
- **Diagnóstico seguro (`diagnostics.py`):** descarga JSON de diagnóstico desde la ficha del dispositivo censurando automáticamente cualquier `api_key` o token con `async_redact_data`.
- **Traducciones completas:** Español (`es`) e Inglés (`en`).

---

## Instalación

### Opción 1 — Vía HACS (Recomendada)

1. Abre **HACS** en Home Assistant.
2. Pulsa los tres puntos (`⋮`) arriba a la derecha → **Repositorios personalizados** (*Custom repositories*).
3. Añade la URL de este repositorio de GitHub (`https://github.com/jcardamu/ha-homelab-monitor`) y selecciona categoría **Integration**.
4. Busca **Homelab Proxmox & Docker Monitor** en HACS y pulsa **Descargar**.
5. **Reinicia Home Assistant**.

### Opción 2 — Instalación Manual

1. Copia la carpeta `custom_components/homelab_monitor` dentro de `<config>/custom_components/homelab_monitor` en tu servidor de Home Assistant.
2. **Reinicia Home Assistant**.

---

## Configuración Inicial

1. Ve a **Ajustes → Dispositivos y servicios → + Añadir integración**.
2. Busca **Homelab Proxmox & Docker Monitor**.
3. Introduce:
   - **URL del servidor backend:** por ejemplo `http://192.168.1.220:8080` o `https://monitor.homelab.ts.net`.
   - **API Key:** tu clave Bearer configurada en el backend (`.env` / `config.yaml`).
   - **Verificar certificado SSL:** desactívalo solo si usas HTTPS autofirmado en LAN/VPN.
   - **Intervalo de actualización:** por defecto `15` segundos (rango `5–300 s`).
4. Desde el botón **Configurar** de la integración puedes modificar el intervalo, habilitar/deshabilitar botones de control o activar/desactivar eventos de alerta sin perder tus entidades.

---

## Panel Lovelace y Automatizaciones

Consulta [`dashboard_example.yaml`](dashboard_example.yaml) para copiar un panel completo con gauges de CPU/RAM, histórico 24h, estado de nodos/VMs/LXC, botones con confirmación y un ejemplo listo de automatización móvil sobre el evento `homelab_monitor_alert_triggered`.

---

## Servicios Disponibles

| Servicio | Descripción |
| :--- | :--- |
| `homelab_monitor.refresh_telemetry` | Fuerza una recolección inmediata en el backend y actualiza todas las entidades. |
| `homelab_monitor.docker_action` | Ejecuta `start`, `restart` o `stop` sobre un contenedor Docker. |
| `homelab_monitor.proxmox_action` | Ejecuta `start`, `reboot`, `shutdown` o `stop` sobre una VM QEMU o LXC de Proxmox. |
| `homelab_monitor.wake_on_lan` | Envía un paquete mágico Wake-on-LAN desde el backend hacia una dirección MAC. |
