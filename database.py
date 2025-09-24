import os
import json
import logging
import sqlalchemy
from sqlalchemy.sql import text
from google.cloud.sql.connector import Connector, IPTypes
from dotenv import load_dotenv
from typing import Optional, Dict, List
from datetime import datetime

# Configure logging
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)
logger.info("Initializing database.py")

# Load environment variables
load_dotenv()
logger.info("Loaded .env file")

class DatabaseManager:
    def __init__(self):
        """Initialize the database connection based on environment."""
        logger.debug("Entering DatabaseManager.__init__")
        self.environment = os.getenv("ENVIRONMENT", "local")
        self.instance_connection_name = os.getenv("INSTANCE_CONNECTION_NAME")
        self.db_user = os.getenv("DB_USER")
        self.db_pass = os.getenv("DB_PASS")
        self.db_name = os.getenv("DB_NAME")
        
        logger.debug(f"Environment: {self.environment}, instance={self.instance_connection_name}, user={self.db_user}, db={self.db_name}")
        
        if not all([self.db_user, self.db_pass, self.db_name]):
            logger.error("Missing Cloud SQL credentials in .env file")
            raise ValueError("Cloud SQL credentials are not properly set in .env file")
        
        if self.environment == "production" and not self.instance_connection_name:
            logger.error("INSTANCE_CONNECTION_NAME required in production environment")
            raise ValueError("INSTANCE_CONNECTION_NAME not set in .env file")
        
        self.connector = None
        self.pool = None
        self.connect()
        self.create_table()

    def connect(self):
        """Establish a connection pool to the Cloud SQL database."""
        logger.debug(f"Creating connection pool for environment: {self.environment}")
        try:
            if self.environment == "local":
                # Use direct pymysql connection via Cloud SQL Auth Proxy
                self.pool = sqlalchemy.create_engine(
                    f"mysql+pymysql://{self.db_user}:{self.db_pass}@127.0.0.1:3306/{self.db_name}"
                )
                logger.info("Successfully created connection pool via Cloud SQL Auth Proxy")
            else:
                # Use Cloud SQL Python Connector for production
                self.connector = Connector(ip_type=IPTypes.PUBLIC)
                def getconn():
                    conn = self.connector.connect(
                        self.instance_connection_name,
                        "pymysql",
                        user=self.db_user,
                        password=self.db_pass,
                        db=self.db_name
                    )
                    return conn
                self.pool = sqlalchemy.create_engine(
                    "mysql+pymysql://",
                    creator=getconn
                )
                logger.info("Successfully created connection pool via Cloud SQL Connector")
        except Exception as e:
            logger.error(f"Failed to connect to Cloud SQL: {e}")
            raise

    def create_table(self):
        """Create the rcs_sessions table if it doesn't exist."""
        logger.debug("Creating rcs_sessions table")
        try:
            with self.pool.connect() as conn:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS rcs_sessions (
                        session_id VARCHAR(36) PRIMARY KEY,
                        email VARCHAR(255) NOT NULL,
                        rich_cards JSON NOT NULL,
                        bot_response JSON NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                """))
                conn.commit()
                logger.info("rcs_sessions table created or already exists")
        except Exception as e:
            logger.error(f"Error creating table: {e}")
            raise

    def check_email_exists(self, email: str) -> bool:
        """Check if an email already exists in the rcs_sessions table."""
        logger.debug(f"Checking if email {email} exists in rcs_sessions")
        try:
            with self.pool.connect() as conn:
                select_query = text("""
                    SELECT EXISTS (
                        SELECT 1 FROM rcs_sessions WHERE email = :email
                    ) as email_exists
                """)
                result = conn.execute(select_query, {"email": email}).fetchone()
                exists = bool(result[0])
                logger.info(f"Email {email} {'exists' if exists else 'does not exist'} in rcs_sessions")
                return exists
        except Exception as e:
            logger.error(f"Error checking email existence: {e}")
            raise

    def insert_session(self, session_id: str, email: str, rich_cards: List[Dict], bot_response: Dict):
        """Insert a new RCS session into the database."""
        logger.debug(f"Inserting session {session_id} for email {email}")
        try:
            with self.pool.connect() as conn:
                insert_query = text("""
                    INSERT INTO rcs_sessions (session_id, email, rich_cards, bot_response)
                    VALUES (:session_id, :email, :rich_cards, :bot_response)
                """)
                rich_cards_json = json.dumps(rich_cards)
                bot_response_json = json.dumps(bot_response)
                conn.execute(
                    insert_query,
                    {
                        "session_id": session_id,
                        "email": email,
                        "rich_cards": rich_cards_json,
                        "bot_response": bot_response_json
                    }
                )
                conn.commit()
                logger.info(f"Successfully inserted session {session_id}")
        except Exception as e:
            logger.error(f"Error inserting session: {e}")
            raise

    def get_session(self, session_id: str) -> Optional[Dict]:
        """Retrieve an RCS session by session ID."""
        logger.debug(f"Retrieving session {session_id}")
        try:
            with self.pool.connect() as conn:
                select_query = text("""
                    SELECT session_id, email, rich_cards, bot_response, created_at
                    FROM rcs_sessions
                    WHERE session_id = :session_id
                """)
                result = conn.execute(select_query, {"session_id": session_id}).fetchone()
                
                if result:
                    logger.info(f"Found session {session_id}")
                    return {
                        "session_id": result[0],
                        "email": result[1],
                        "rich_cards": json.loads(result[2]),
                        "bot_response": json.loads(result[3]),
                        "created_at": result[4]
                    }
                logger.warning(f"No session found for ID {session_id}")
                return None
        except Exception as e:
            logger.error(f"Error retrieving session: {e}")
            raise

    def close(self):
        """Close the database connection pool."""
        logger.debug("Closing database connection pool")
        try:
            if self.pool:
                self.pool.dispose()
                logger.info("Connection pool disposed")
            if self.connector:
                self.connector.close()
                logger.info("Cloud SQL connector closed")
        except Exception as e:
            logger.error(f"Error closing connection: {e}")

def test_connection():
    """Test the database connection and log the result."""
    logger.info("Running test_connection")
    try:
        db = DatabaseManager()
        db.close()
        logger.info("Test connection successful")
        return True
    except Exception as e:
        logger.error(f"Test connection failed: {e}")
        return False

if __name__ == "__main__":
    test_connection()