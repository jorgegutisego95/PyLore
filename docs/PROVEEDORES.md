# Proveedores de IA en PyLore

Estado a **diciembre de 2026**.

## 1. Lo que hay implementado

PyLore usa **API keys** de los tres proveedores, con el SDK oficial de cada uno:

| Proveedor | Módulo | SDK | Razonamiento |
|---|---|---|---|
| Google Gemini | `pylore/proveedores/gemini.py` | `google-genai` | `thinking_level` (low…xhigh) |
| OpenAI (ChatGPT) | `pylore/proveedores/openai_api.py` | `openai` (Responses API) | `reasoning.effort` (low…high) |
| Anthropic (Claude) | `pylore/proveedores/anthropic_api.py` | `anthropic` | `output_config.effort` (low…xhigh), respaldo de servidor ante rechazos |

- **Claves:** se pegan en la interfaz (asistente o Ajustes). Antes de guardarlas se comprueban
  pidiendo la lista de modelos, que no gasta cuota. Se guardan en el **llavero del sistema** con
  `keyring` (servicio `pylore`); si no hay llavero, en un archivo local solo legible por el usuario.
  El `.env` sigue valiendo como reserva para la CLI.
- **Modelos:** se listan en vivo desde la API de cada proveedor.
- **Respaldo:** `Ajustes.respaldo` define una cadena de modelos (de cualquier proveedor). El
  traductor cambia de modelo ante cuota agotada, clave no válida o modelo inexistente.

```
pylore/proveedores/
├── base.py           Interfaces (Proveedor, ClienteLLM, Credenciales, Secreto) y errores comunes
├── gemini.py         Google Gemini
├── openai_api.py     OpenAI (Responses API)
├── anthropic_api.py  Anthropic (Messages API)
└── __init__.py       Registro (_FABRICAS), crear_cliente(), listar_modelos()
```

Para añadir otro proveedor:

1. Crea un módulo con una subclase de `Proveedor` (`info`, `crear_cliente`, `listar_modelos`) y
   otra de `ClienteLLM` (`generar`) que traduzca sus errores a los normalizados.
2. Regístralo en `_FABRICAS` y añade su id a `config.PROVEEDORES_VALIDOS`.

## Por qué no hay «Iniciar sesión con…»

Se decidió usar **solo API keys** porque:

- **Google:** no existe una vía oficial para obtener una API key iniciando sesión. Hay OAuth para la
  API de Gemini, pero exige una pantalla de consentimiento verificada y factura al proyecto de la
  app.
- **Anthropic:** prohíbe expresamente que apps de terceros ofrezcan el login de Claude.ai o usen
  las credenciales de los planes Free, Pro o Max.
- **OpenAI:** tiene «Sign in with ChatGPT» con uso del plan para apps locales de código abierto (ver
  abajo). Es la única vía viable y queda como posible mejora futura.

## 2. Vías oficiales por proveedor

### Google (Gemini)

| Vía | Qué es | Encaje en esta app |
|---|---|---|
| **API key de Google AI Studio** (actual) | El usuario crea una clave en https://aistudio.google.com/apikey | Ya implementada. Es la vía que Google describe como la más sencilla. |
| **OAuth 2.0 de Google** (Gemini API) | Guía oficial «Authentication with OAuth quickstart». Usa una aplicación de tipo **Desktop app** y el *scope* `https://www.googleapis.com/auth/generative-language.retriever` (y `cloud-platform` en el ejemplo de `gcloud`). | Viable para una app de escritorio. Requiere un proyecto de Google Cloud con la Generative Language API activada, una pantalla de consentimiento y un ID de cliente por plataforma. Google indica que esa configuración es para pruebas y que, para usuarios externos, hay que **añadir y verificar los scopes**. La facturación y las cuotas son las del proyecto, no una suscripción personal de Gemini. |
| **Vertex AI** con credenciales de Google Cloud | Para usuarios con proyecto de Google Cloud y facturación | Posible como proveedor aparte (`google-genai` admite `vertexai=True`). No hay vía oficial para gastar una suscripción de consumo («Google AI Pro») desde apps de terceros. |

### Anthropic (Claude)

- **Vía oficial para apps de terceros: API key de la Claude Console** (o Claude a través de
  Amazon Bedrock, Google Cloud Vertex AI o Microsoft Foundry). Cada usuario pondría **su propia**
  API key.
- **Prohibido usar el inicio de sesión de Claude.ai en apps de terceros.** La página legal de
  Claude Code dice que Anthropic no permite que terceros ofrezcan el login de Claude.ai ni que
  enruten peticiones con credenciales de los planes Free, Pro, Max o Ultra. Tampoco se pueden
  recoger, guardar ni intermediar credenciales o tokens de sesión de Claude.ai.
- No he encontrado un programa oficial «Sign in with Claude» para desarrolladores externos.
- **Conclusión:** proveedor `anthropic_apikey` con el SDK oficial `anthropic` y la clave en `.env`
  (`ANTHROPIC_API_KEY`). Nada de OAuth.

### OpenAI (ChatGPT / Codex)

- **API key de la OpenAI Platform**: vía clásica; el usuario paga el uso de la API.
- **«Sign in with ChatGPT» con uso del plan** (anunciado en el DevDay de 2026): un usuario con plan
  **Go, Plus, Pro o Business** puede autorizar que una app gaste su plan, sin crear una API key.
  - Para **apps de código abierto o alojadas en local** (este caso) hay una ruta documentada sin
    secreto de cliente. Es un flujo OAuth *authorization code* con **PKCE** en el navegador del
    sistema y redirección a un *loopback* `http://127.0.0.1:<puerto>/…` (`localhost` no se admite).
  - Los *scopes* son `openid profile email` más `offline_access resource.invoke chatgpt.tokens.use.direct`,
    y el *resource* es `https://api.openai.com/v1`.
  - El token se usa contra la **Responses API**.
  - Para **apps comerciales o alojadas** hay que rellenar un formulario de interés y pasar una
    revisión.
  - El usuario puede limitar el uso por app y desconectarla en ChatGPT, en
    *Settings → Security and login → Login connections*.
- **Conclusión:** es la única de las tres vías de «inicio de sesión con suscripción» que hoy está
  documentada para apps locales. Encaja con este diseño: el servidor ya escucha en `127.0.0.1` y
  bastaría un `ClienteLLM` para la Responses API. Antes de implementarla conviene releer la
  documentación y sus limitaciones de vista previa, porque es reciente y puede cambiar.

## 3. Posibles mejoras

1. **Sign in with ChatGPT** (uso del plan) para usuarios sin API key.
2. **OAuth de Google**, solo si compensa el coste de verificar la pantalla de consentimiento.

## Fuentes

- Google: https://ai.google.dev/gemini-api/docs/oauth (redirige a https://aistudio.google.com/docs/oauth)
- Anthropic: https://code.claude.com/docs/en/legal-and-compliance · https://platform.claude.com/docs/en/api/getting-started
- OpenAI: https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites ·
  https://developers.openai.com/siwc · https://developers.openai.com/siwc/token-sharing-open-source
