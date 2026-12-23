# Archivos de terceros servidos por OIP

Se sirven desde `/estaticos/`, nunca desde un CDN (CSP `default-src 'self'`). Se bajaron una sola vez del registro de npm y se verificó su SHA-256. Una prueba (`tests/test_t43_vistas.py`) vuelve a comprobar cada huella contra esta tabla.

| Archivo | Paquete y versión | URL del `.tgz` | SHA-256 | Licencia |
|---|---|---|---|---|
| `htmx.min.js` | `htmx.org` 2.0.11 (`package/dist/htmx.min.js`) | https://registry.npmjs.org/htmx.org/-/htmx.org-2.0.11.tgz | `d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717` | 0BSD |
| `fuentes/InterVariable-subset.woff2` | `inter-ui` 4.1.1 (`package/variable-latin/InterVariable-subset.woff2`) | https://registry.npmjs.org/inter-ui/-/inter-ui-4.1.1.tgz | `6729dfb89cf8331936bba17c452d74207b5850c96d550e5ad8351db4aa97b287` | SIL OFL 1.1 |
| `fuentes/InterVariable-Italic-subset.woff2` | `inter-ui` 4.1.1 (`package/variable-latin/InterVariable-Italic-subset.woff2`) | https://registry.npmjs.org/inter-ui/-/inter-ui-4.1.1.tgz | `23961ac7e44edbeae75fa4c63895d51ded2dae7d21c9ddb209163246d7204ee9` | SIL OFL 1.1 |
| `fuentes/LICENSE-OFL.txt` | `inter-ui` 4.1.1 (`package/LICENSE.txt`) | https://registry.npmjs.org/inter-ui/-/inter-ui-4.1.1.tgz | `cc36dd53b88f8c7f138b9708e0c4b598816e4e52c7e252859e67e1e7edbcf117` | SIL OFL 1.1 |
| `iconos.svg` | `lucide-static` 1.96.0 (`package/icons/*.svg`, los que usa OIP en una sola tira: `scripts/armar_iconos.py`) | https://registry.npmjs.org/lucide-static/-/lucide-static-1.96.0.tgz | `6c7fd821a185ba01b1969b54858687985dae7ab5d0004f25770e225b347f8c09` | ISC |
| `LICENSE-LUCIDE.txt` | `lucide-static` 1.96.0 (`package/LICENSE`) | https://registry.npmjs.org/lucide-static/-/lucide-static-1.96.0.tgz | `b495047bd93a9b06913511076f504daba17d5bbeb3e0650f3bb53a4220329c57` | ISC |

- **Inter** es de Rasmus Andersson. El subconjunto latino no trae la flecha `→`: no se usa en los textos de la interfaz.
- **Lucide** (los iconos) es de sus colaboradores; parte viene de Feather, de Cole Bemis (MIT). `iconos.svg` se arma con un script a partir del paquete: para agregar uno, ponlo al final de `ICONOS`, sube `VERSION`, corre el script y actualiza aquí la huella.
- `marca.svg` es de OIP.
- HTMX se configura con `<meta name="htmx-config">` (`allowEval: false`, `includeIndicatorStyles: false`, `selfRequestsOnly: true`) y sin atributos `hx-on`.
- No hay JavaScript propio ni "islas" (design.md §10).
