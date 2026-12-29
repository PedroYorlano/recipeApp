import { ScrollViewStyleReset } from 'expo-router/html';
import type { PropsWithChildren } from 'react';

/**
 * Al autocompletar, el navegador pinta el campo de amarillo o celeste con un estilo que no se puede
 * pisar. Se recorta ese fondo a las letras (que van en marrón) y así se ve el campo de siempre.
 */
const WEB_CSS = `
body { background-color: #FFF9EC; }
input, textarea, select { outline: none; }
input:-webkit-autofill, input:-webkit-autofill:hover, input:-webkit-autofill:focus { -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: #3F3128; caret-color: #3F3128; transition: background-color 99999s; }
`;

/**
 * HTML raíz de la web (solo se usa en el export estático, nunca en nativo).
 * Acá van el manifest y los metas de la PWA.
 */
export default function Root({ children }: PropsWithChildren) {
  return (
    <html lang="es">
      <head>
        <meta charSet="utf-8" />
        <meta httpEquiv="X-UA-Compatible" content="IE=edge" />
        {/* maximum-scale=1: iOS hace zoom al enfocar campos con letra < 16px. Así no lo hace,
            y el pellizco para hacer zoom sigue andando (iOS lo ignora para eso). */}
        <meta
          name="viewport"
          content="width=device-width, initial-scale=1, maximum-scale=1, shrink-to-fit=no, viewport-fit=cover"
        />
        <meta name="description" content="Tu recetario, planificador semanal y lista de compras." />

        {/* PWA */}
        <link rel="manifest" href="/manifest.json" />
        <meta name="theme-color" content="#FFF9EC" />
        <meta name="mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-capable" content="yes" />
        <meta name="apple-mobile-web-app-title" content="Pizca" />
        <meta name="apple-mobile-web-app-status-bar-style" content="default" />
        <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png" />

        <ScrollViewStyleReset />
        <style dangerouslySetInnerHTML={{ __html: WEB_CSS }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
