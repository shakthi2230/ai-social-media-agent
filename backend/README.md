# AI Social Media Marketing Agent — Phase 1 API

The API crawls a public company website and uses OpenAI to return a structured company profile. Crawling is limited to a small set of same-host pages. Local, private, and non-public IP destinations are rejected.

## Windows setup

Open PowerShell in the project root (`ai-social-media-agent`):

```powershell
cd backend
..\venv\Scripts\Activate.ps1
Copy-Item .env.example .env
```

Edit `backend\.env` and set `OPENAI_API_KEY` to your key. The key is loaded from `.env` and is never returned by the API. If you use the existing backend virtual environment instead, activate it with `venv\Scripts\Activate.ps1` from `backend`.

If you need to install dependencies in the active environment:

```powershell
python -m pip install -r requirements.txt
crawl4ai-setup
```

## Run

From the `backend` directory, start the server with:

```powershell
python -m uvicorn app.main:app --reload
```

The health endpoint is `http://127.0.0.1:8000/health`.

## Test with Swagger UI

Open `http://127.0.0.1:8000/docs`, expand `POST /api/company/analyze`, select **Try it out**, and submit:

```json
{
  "website_url": "https://example.com"
}
```

The response contains `success` and `company_profile` with nullable scalar fields and empty arrays when the source provides no evidence. Invalid URLs return 422, crawl failures return 502, and missing OpenAI configuration or analysis failures return 503.

## API

`POST /api/company/analyze`

```json
{"website_url": "https://example.com"}
```
