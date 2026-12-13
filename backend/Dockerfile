
FROM maven:3.9.9-eclipse-temurin-17

WORKDIR /app

# Install Python, pip, virtual environment and Git
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv git \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Copy CodeGraph backend
COPY . .

# Build and install official ProLeap 4.0.0 from source
RUN git clone --depth 1 https://github.com/uwol/proleap-cobol-parser.git /tmp/proleap-cobol-parser \
    && mvn -q -f /tmp/proleap-cobol-parser/pom.xml -DskipTests install

# Build CodeGraph's Java wrapper
RUN cd proleap-parser && mvn -q \
    -DskipTests package dependency:build-classpath \
    -Dmdep.outputFile=target/classpath.txt

# Start FastAPI
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-10000}"]
