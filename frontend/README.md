# Callia for Roshod: dashboard

React + Vite web dashboard for Roshod staff. Plain JavaScript and CSS.

## Run in development

```bash
npm install
npm run dev          # http://localhost:5173
```

The dev server forwards `/api` (including the `/api/ws/live` WebSocket) to the
FastAPI backend at `http://127.0.0.1:8000`, so start the backend first.

## Build for production

```bash
npm run build        # output in dist/
npm run preview      # serve dist/ locally to check it
```

Serve `dist/` from the same origin as the API (for example behind one reverse
proxy), so the session cookie and WebSocket work without CORS.

## Notes

- Bangla text uses Noto Sans Bengali, bundled from `@fontsource/noto-sans-bengali` (no CDN).
- All times are shown in Bangladesh time (Asia/Dhaka); money as ৳3,005.
- The branch filter is remembered in the browser (localStorage) and shared by all screens.
- Writes send `X-CSRF-Token` copied from the `callia_csrf` cookie.
