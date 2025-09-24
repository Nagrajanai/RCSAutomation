import re
import random
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def generate_bot_name(url):
    # Extract domain name between www. and .com (or .net, .org, etc.)
    match = re.search(r"https?://(?:www\.)?([a-zA-Z0-9\-]+)\.", url)
    if match:
        name = match.group(1)
        random_id = random.randint(1000, 9999)
        return f"{name}{random_id}"
    return None


def is_business_email(email: str) -> bool:
    """Check if an email is a business email or a personal email."""
    logger.debug(f"Checking email type for {email}")
    personal_domains = {
        'gmail.com',
        'outlook.com',
        'yahoo.com',
        'hotmail.com',
        'aol.com',
        'icloud.com',
        'protonmail.com'
    }
    try:
        domain = email.lower().split('@')[-1]
        is_business = domain not in personal_domains
        logger.info(f"Email {email} is {'business' if is_business else 'personal'}")
        return is_business
    except Exception as e:
        logger.error(f"Error checking email type: {e}")
        raise
