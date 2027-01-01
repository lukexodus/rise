import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react-swc';
import path from 'path';

// D59: removed the version-suffixed import aliases (e.g. 'vaul@1.1.2': 'vaul').
// They existed only to paper over broken import specifiers in the deleted
// generic-template scaffold files (src/components/ui/*, removed in D59).
// All remaining source files use plain package specifiers.
export default defineConfig({
  plugins: [react()],
  resolve: {
    extensions: ['.js', '.jsx', '.ts', '.tsx', '.json'],
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  build: {
    target: 'esnext',
    outDir: 'dist',
  },
  server: {
    port: 3000,
    open: true,
  },
});
