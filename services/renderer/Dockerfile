FROM python:3.11-slim
ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ python3-dev \
    ffmpeg libcairo2-dev libpango1.0-dev pkg-config \
    texlive-latex-extra texlive-fonts-recommended dvisvgm \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY main.py .
# Architecture-component library — copied into each Manim scene's working
# directory by _manim_step so generated code can `from architecture_components
# import *`. Lives at /app on the image; shutil.copy moves it per-render.
COPY architecture_components.py /app/architecture_components.py
RUN python3 -c "from manim import *; print('Manim ready')"
RUN python3 -c "from architecture_components import Client, Database, connect, flow_packet; print('Components ready')"

EXPOSE 8080
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
