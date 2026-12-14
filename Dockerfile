# Start fra et lille officielt Python-image
FROM python:3.12-slim
# Arbejdsmappen inde i containeren
WORKDIR /code
# Kopiér først kun requirements, så Docker kan genbruge laget når koden ændres
COPY requirements.txt .
# Installér afhængigheder (uden cache for at holde imaget lille)
RUN pip install --no-cache-dir -r requirements.txt
# Kopiér resten af koden
COPY . .
# Fortæl at containeren lytter på port 8000
EXPOSE 8000
# Start webserveren, tilgængelig udefra (0.0.0.0)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
