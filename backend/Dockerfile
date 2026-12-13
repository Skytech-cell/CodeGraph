FROM maven:3.9.9-eclipse-temurin-17

WORKDIR /app

# Install Python and virtual environment support
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv \
    && rm -rf /var/lib/apt/lists/*

# Install backend Python dependencies
COPY requirements.txt .
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Copy backend source
COPY . .

# Build the Java COBOL parser and its dependency classpath
RUN mvn -q -f proleap-parser/pom.xml \
    -DskipTests package dependency:build-classpath \
    -Dmdep.outputFile=target/classpath.txt

# Render supplies the PORT environment variable
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-10000}"]
