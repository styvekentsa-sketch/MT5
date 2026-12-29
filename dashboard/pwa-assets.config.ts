import { defineConfig, minimal2023Preset } from "@vite-pwa/assets-generator/config";

// Génère les icônes PWA depuis public/logo.svg : `npm run generate-pwa-assets`
// Fond des icônes Apple / maskable = couleur de la tuile du logo : le système arrondit lui-même les coins.
const DARK_BACKGROUND = "#111317";

export default defineConfig({
  headLinkOptions: { preset: "2023" },
  preset: {
    ...minimal2023Preset,
    maskable: { ...minimal2023Preset.maskable, resizeOptions: { background: DARK_BACKGROUND } },
    apple: { ...minimal2023Preset.apple, resizeOptions: { background: DARK_BACKGROUND } },
  },
  images: ["public/logo.svg"],
});
