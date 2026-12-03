import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// One self-contained script and stylesheet in ../docs/assets. Nothing is fetched at runtime.
export default defineConfig({
  plugins: [react()],
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  build: {
    outDir: '../docs/assets',
    emptyOutDir: false,
    target: 'es2019',
    cssCodeSplit: false,
    assetsInlineLimit: 100000,
    lib: { entry: 'src/main.tsx', name: 'RYDIllustrations', formats: ['iife'], fileName: () => 'illustrations.js', cssFileName: 'illustrations' },
  },
})
