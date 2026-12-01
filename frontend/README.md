# SocialOS frontend

React, Vite and Tailwind CSS frontend for the existing FastAPI service.

## Start the frontend

In PowerShell, from the project root:

```powershell
cd frontend
npm install
Copy-Item .env.example .env
npm run dev
```

Open `http://127.0.0.1:5173`. Start FastAPI separately from another PowerShell window:

```powershell
cd backend
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

The frontend reads `VITE_API_BASE_URL` from `frontend/.env`. Leave it blank during development to use Vite's `/api`, `/health`, and `/static` proxy to `http://127.0.0.1:8000`; set it to the backend origin when connecting directly (for example, in a deployed build). The API enables CORS for the Vite development and preview origins.

## Build

```powershell
cd frontend
npm run build
```

The UI uses existing company, research, post generation, image generation, post editing, approval, and publish endpoints. The backend has no reject endpoint; Reject is shown as unavailable. Publish responses in dry-run mode are labelled accordingly.

The interface uses a light, responsive pastel design. The Studio can show up to five posts at a time; the current post API does not associate individual drafts with their research sources, so source citations are shown in Research & Trends rather than guessed on post cards. API keys remain backend-managed and are never displayed in the UI.
