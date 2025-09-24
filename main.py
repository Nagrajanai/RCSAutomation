from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from pydantic import HttpUrl, EmailStr
from scraper import scrape_page
from summarizer import quick_summarize
from rich_card_builder import build_rich_card
from send_email import send_rcs_email
import asyncio
from urllib.parse import urlparse
import logging
import uuid
import json
import http.client
from dotenv import load_dotenv
import os
import google.generativeai as genai
from typing import Optional, List, Dict
from database import DatabaseManager
from helpers import generate_bot_name, is_business_email

# Configure logging
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        # logging.FileHandler('app.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)
logger.info("Starting main.py")

# Load environment variables
load_dotenv()
logger.info("Loaded .env file")

app = FastAPI(title="Website Scraper API (Enhanced for RCS)")
db_manager = None

email_url = os.getenv("EMAIL_URL")

# Mount static files
app.mount("/static", StaticFiles(directory="static"), name="static")

# Set up Jinja2 templates
templates = Jinja2Templates(directory="templates")

@app.on_event("startup")
async def startup_event():
    """Initialize the database manager on startup."""
    global db_manager
    logger.info("Executing startup event")
    try:
        db_manager = DatabaseManager()
        logger.info("Database manager initialized successfully")
    except Exception as e:
        logger.error(f"Failed to initialize database manager: {e}")
        raise

@app.on_event("shutdown")
async def shutdown_event():
    """Close the database connection on shutdown."""
    logger.info("Executing shutdown event")
    if db_manager:
        db_manager.close()

@app.get("/health")
async def health_check():
    """Simple endpoint to check if the server is running."""
    logger.info("Health check endpoint called")
    return {"status": "Server is running"}

async def generate_dynamic_buttons(title: str, description: str, url: str, next_interaction: str = None) -> List[Dict]:
    """Generate dynamic quick reply buttons for the next interaction using Gemini-1.5 pro."""
    logger.debug(f"Generating buttons for title={title}, url={url}")
    try:
        title = title.strip() if title and title.strip() else "News Summary"
        description = description.strip() if description and description.strip() else "Explore news and insights."
        url = url.strip() if url and url.strip() else "https://example.com"
        
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            logger.error("Gemini API key not found")
            return [{"type": "postback", "title": "View Details", "payload": f"goto_{next_interaction}", "execute": next_interaction}] if next_interaction else []

        genai.configure(api_key=api_key)
        model = genai.GenerativeModel('gemini-1.5-pro')
        input_text = f"Title: {title}\nDescription: {description}\nURL: {url}"[:500]
        
        prompt = (
            f"Based on the following content, generate up to two concise (3-8 words) quick reply button titles that are action-oriented, engaging, and relevant to the content. Avoid generic terms like 'Show Next' or 'Explore More'. Return the titles as a JSON array of strings.\n\n"
            f"Content:\n{input_text}\n\n"
            f"Example output: [\"Discover New Styles\", \"Shop Now Online\"]\n"
            f"Return only the JSON array, no markdown or extra text."
        )

        max_retries = 3
        for attempt in range(max_retries):
            try:
                response = await model.generate_content_async(prompt)
                raw_content = response.text.strip().strip('```json').strip('```')
                button_titles = json.loads(raw_content)
                if not isinstance(button_titles, list) or not all(isinstance(t, str) for t in button_titles):
                    logger.warning(f"Invalid Gemini response: {raw_content}")
                    raise ValueError("Response is not a list of strings")
                
                valid_buttons = [t.strip() for t in button_titles if t.strip() and 3 <= len(t.strip().split()) <= 8]
                if not valid_buttons:
                    logger.warning("No valid button titles")
                    raise ValueError("No valid button titles")

                quick_replies = [
                    {"type": "postback", "title": title, "payload": f"goto_{next_interaction}_{i}", "execute": next_interaction}
                    for i, title in enumerate(valid_buttons[:2])
                ]
                logger.info(f"Generated quick replies: {quick_replies}")
                return quick_replies
            except Exception as e:
                logger.warning(f"Attempt {attempt + 1} failed: {e}")
                if attempt < max_retries - 1:
                    await asyncio.sleep(1)
                continue

        logger.error("All retries failed for button generation")
        return [{"type": "postback", "title": "View Details", "payload": f"goto_{next_interaction}", "execute": next_interaction}] if next_interaction else []
    except Exception as e:
        logger.error(f"Error generating dynamic buttons: {e}")
        return [{"type": "postback", "title": "View Details", "payload": f"goto_{next_interaction}", "execute": next_interaction}] if next_interaction else []

async def create_nativemsg_bot(rich_cards: List[Dict], url: str, bot_name: str, api_token: str) -> Dict:
    """Create a bot on NativeMSG with connected interactions based on rich cards."""
    logger.debug(f"Creating NativeMSG bot for url={url}")
    try:
        if not api_token:
            logger.error("NativeMSG API token not provided")
            raise ValueError("NativeMSG API token is required")

        final_bot_name = bot_name or f"Bot for {urlparse(url).netloc}"
        interactions = []

        for idx, card in enumerate(rich_cards, 1):
            message = {
                "text": f"{card['title']}\n\n{card['text']}",
                "mediaType": "image",
                "media": card.get("media", "") or "https://example.com/placeholder.jpg",
                "richCard": {"cardOrientation": "VERTICAL", "mediaHeight": "MEDIUM"},
                "buttons": card.get("buttons", []),
                "quickReplies": card.get("quickReplies", [])
            }
            interaction = {
                "name": f"Interaction #{idx}",
                "intents": ["show_content", f"content_{idx}"],
                "actions": [{"send": {"message": message}, "type": "RichCard", "name": f"Send Rich Card #{idx}"}]
            }
            interactions.append(interaction)

        welcome_message = {
            "text": f"Welcome to the {urlparse(url).netloc} RCS Bot! Explore the latest content.",
            "richCard": {"cardOrientation": "VERTICAL", "mediaHeight": "MEDIUM"},
            "quickReplies": [{"type": "postback", "title": "Start Exploring", "payload": "start_exploring", "execute": "Interaction #1"}]
        }
        welcome_interaction = {
            "name": "Welcome Interaction",
            "intents": ["start", "welcome"],
            "actions": [{"send": {"message": welcome_message}, "type": "RichCard", "name": "Send Welcome Message"}]
        }
        interactions.insert(0, welcome_interaction)

        payload = {"name": final_bot_name, "interactions": interactions}
        logger.debug(f"NativeMSG bot payload: {json.dumps(payload, indent=2)}")

        connection = http.client.HTTPSConnection("api.nativemsg.com")
        headers = {"Authorization": f"Bearer {api_token}", "Content-Type": "application/json"}
        connection.request("POST", "/v1/bots", json.dumps(payload), headers)
        response = connection.getresponse()
        response_data = response.read().decode('utf-8')

        logger.info(f"NativeMSG response: Status {response.status}")
        if response.status != 200:
            logger.error(f"Failed to create bot: {response_data}")
            raise HTTPException(status_code=500, detail=f"Failed to create bot: {response_data}")

        return json.loads(response_data)
    except Exception as e:
        logger.error(f"Error creating NativeMSG bot: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create bot: {str(e)}")

@app.get("/scrape")
async def crawl_website(url: HttpUrl, email: EmailStr):
    """Crawl a website, generate rich cards with dynamic buttons, create a NativeMSG bot, and send an email."""
    logger.info(f"Attempting to scrape URL: {url}, Email: {email}")
    try:
        # Check if email is business or personal
        if not is_business_email(email):
            logger.warning(f"Personal email {email} used for RCS session")
            raise HTTPException(
                status_code=403,
                detail="Personal email addresses do not have access to generate RCS."
            )

        db_manager = DatabaseManager()
        # Check if email already exists in database
        if db_manager.check_email_exists(email):
            logger.warning(f"Email {email} already used for RCS session")
            raise HTTPException(
                status_code=400,
                detail="This email is already used to create RCS. For more information, contact support team."
            )

        api_token = os.getenv("NATIVEMSG_API_TOKEN")
        visited = set()
        to_visit = {str(url)}
        base_domain = urlparse(str(url)).netloc
        results = []

        while to_visit and len(visited) < 10:
            current_url = to_visit.pop()
            if current_url in visited:
                continue
            visited.add(current_url)

            logger.debug(f"Scraping page: {current_url}")
            page_data, new_links = await scrape_page(current_url, visited, base_domain)
            if page_data:
                summary = await quick_summarize(page_data["text"], page_data["url"])
                rich_card = build_rich_card(page_data, summary)
                rich_card["title"] = summary.get("title", "News Summary")
                rich_card["url"] = page_data.get("url", str(url))
                results.append(rich_card)

            to_visit.update(new_links)
            await asyncio.sleep(0.5)
 
        if not results:
            logger.error("No rich cards generated")
            raise HTTPException(status_code=400, detail="No content scraped from the provided URL. Please try again.")

        for idx, card in enumerate(results):
            next_interaction = f"Interaction #{idx + 2}" if idx < len(results) - 1 else None
            next_card = results[idx + 1] if idx < len(results) - 1 else None
            dynamic_quick_replies = await generate_dynamic_buttons(
                title=next_card.get("title", "News Summary") if next_card else card.get("title", "News Summary"),
                description=next_card.get("text", "Explore news and insights.") if next_card else card.get("text", "Explore news and insights."),
                url=next_card.get("url", "") if next_card else card.get("url", ""),
                next_interaction=next_interaction
            )
            card["quickReplies"] = dynamic_quick_replies + [{"type": "call", "title": "Contact Support", "payload": "+12345678901"}]

        bot_name = generate_bot_name(str(url))
        bot_response = await create_nativemsg_bot(results, str(url), bot_name, api_token)
        session_id = str(uuid.uuid4())
        db_manager.insert_session(session_id, email, results, bot_response)
        logger.info(f"Stored session {session_id}")

        direct_link = f"{email_url}/view-rcs/{session_id}"
        await send_rcs_email(email, direct_link)
        logger.info(f"Email sent with link: {direct_link}")

        db_manager.close()
        return {"rich_cards": results, "bot_response": bot_response, "view_link": direct_link}
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Scraping or bot creation failed: {e}")
        raise HTTPException(status_code=500, detail=f"Error: {str(e)}")

@app.get("/view-rcs/{session_id}", response_class=HTMLResponse)
async def view_rcs(session_id: str, request: Request):
    """Serve the RCS cards for a specific session ID."""
    logger.info(f"Viewing session {session_id}")
    session_data = db_manager.get_session(session_id)
    if not session_data:
        logger.error(f"Session {session_id} not found")
        raise HTTPException(status_code=404, detail="Session not found")
    
    rich_cards = session_data["rich_cards"]
    return templates.TemplateResponse("rcs_view.html", {"request": request, "rich_cards": rich_cards})

@app.get("/", response_class=HTMLResponse)
async def serve_home(request: Request):
    """Serve the frontend HTML page."""
    logger.info("Serving home page")
    return templates.TemplateResponse("index.html", {"request": request})

if __name__ == "__main__":
    import uvicorn
    logger.info("Starting Uvicorn server")
    uvicorn.run(app, host="0.0.0.0", port=8001)