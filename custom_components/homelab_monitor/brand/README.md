# Brand Assets (`homelab_monitor`)

Home Assistant carga los iconos y logos de las integraciones desde el repositorio oficial [`home-assistant/brands`](https://github.com/home-assistant/brands) (y a partir de Home Assistant 2026+ también permite assets locales en `custom_components/<domain>/brand/`).

Archivos incluidos en esta carpeta:
- `icon.svg` y `icon.png` (`256x256`) — Icono cuadrado de la integración.
- `logo.svg` y `logo.png` (`512x128`) — Logotipo horizontal para la ficha de la integración.

### Cómo registrar la marca oficialmente en Home Assistant Brands
1. Haz un fork de `https://github.com/home-assistant/brands`.
2. Crea la carpeta `custom_integrations/homelab_monitor/`.
3. Copia `icon.png` (`256x256`), `icon@2x.png` (`512x512`) y `logo.png` (`512x128`) desde aquí.
4. Abre un Pull Request siguiendo la plantilla oficial de `home-assistant/brands`.
