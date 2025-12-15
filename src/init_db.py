import psycopg2
import os
from dotenv import load_dotenv

load_dotenv()

# Retrieved variables
DB_NAME = os.getenv("DB_NAME")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")




def get_connection():
    try:
        conn = psycopg2.connect(
            dbname=DB_NAME,
            user=DB_USER,         
            password=DB_PASSWORD, 
            host=DB_HOST,
            port=DB_PORT
        )
        # Print the connection for debugging purposes
        print(f"Connected to Database: {DB_NAME} on Port:{DB_PORT} on Database Host: {DB_HOST} with User: {DB_USER}")
        return conn
    # catch the exception
    except Exception as e:
        print("Connection failed:", e)
        
        

