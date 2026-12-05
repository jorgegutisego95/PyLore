# Seguridad

## Cómo informar de una vulnerabilidad
No abras una incidencia pública. Usa el aviso privado de seguridad de GitHub:
**Security → Report a vulnerability** en el repositorio. Responderemos lo antes posible.

## Modelo de seguridad
- El servidor de PyLore escucha solo en `127.0.0.1`, comprueba la cabecera `Host` (protección
  frente a *DNS rebinding*) y exige una cabecera propia en las peticiones que modifican datos
  (protección CSRF).
- Las claves de API se guardan en el llavero del sistema (o en un archivo con permisos solo para el
  usuario si no hay llavero). Nunca se devuelven a la interfaz ni se escriben en el registro: el
  registro las sustituye por «clave oculta».
- Los enlaces externos solo se abren si están en una lista cerrada (páginas oficiales de claves).
