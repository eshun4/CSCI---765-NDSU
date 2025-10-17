import psycopg2

def database_connect():
    try:
        conn = psycopg2.connect(
            dbname="dataset_mgmt",
            user="postgres",          # change if you use a different user
            password="Sweetefua@8352", # <-- put your Postgres password here
            host="localhost",
            port="5432"
        )
        print("Connected to PostgreSQL successfully!")
        conn.close()
    except Exception as e:
        print("Connection failed:", e)
        
def main():
    database_connect()
        
        
if __name__ == "__main__":
    main()
