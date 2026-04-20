# Devcontainer-ready image for the marathon-viz project.
#
# Includes:
#   - Python 3.12 with the scientific stack (numpy, matplotlib, contextily, pyproj, gpxpy)
#   - ffmpeg for MP4 export from matplotlib
#   - Node.js 22 (LTS) and npm
#   - Claude Code CLI installed globally
#   - A non-root `vscode` user so the VS Code devcontainer integration
#     mounts the workspace with sensible permissions out of the box.

FROM python:3.12-slim-bookworm

# ---- System packages --------------------------------------------------------
# ffmpeg: required by matplotlib's FFMpegWriter for MP4 output.
# git, curl, build-essential: expected by most devcontainer workflows and
# needed by some pip wheels that fall back to source builds.
# proj-bin, libproj-dev: pyproj ships its own PROJ on most platforms but
# having the system ones available avoids surprises when debugging.
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        git \
        curl \
        ca-certificates \
        gnupg \
        build-essential \
        proj-bin \
        libproj-dev \
        sudo \
    && rm -rf /var/lib/apt/lists/*

# ---- Node.js 22 (LTS) via NodeSource -----------------------------------------
# Needed for `npm` and for installing the Claude Code CLI.
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*


# ---- Non-root user -----------------------------------------------------------
# VS Code's "Dev Containers" extension expects a regular user; creating one
# with UID/GID 1000 matches the default on most Linux hosts so bind-mounted
# files aren't owned by root.
ARG USERNAME=vscode
ARG USER_UID=1000
ARG USER_GID=1000
RUN groupadd --gid $USER_GID $USERNAME \
    && useradd --uid $USER_UID --gid $USER_GID -m -s /bin/bash $USERNAME \
    && echo "$USERNAME ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/$USERNAME \
    && chmod 0440 /etc/sudoers.d/$USERNAME

# ---- Claude Code -------------------------------------------------------------
# Installed as the vscode user so the binary lands in that user's ~/.local/bin
# rather than root's home, which vscode can't read.
USER $USERNAME
RUN curl -fsSL https://claude.ai/install.sh | bash

# Add ~/.local/bin to PATH for every subsequent layer and at runtime.
ENV PATH="/home/${USERNAME}/.local/bin:${PATH}"

USER root

# ---- Python dependencies -----------------------------------------------------
# Copied in early so the layer caches until requirements.txt changes.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /workspace

# Default command: interactive shell. The devcontainer will override this.
CMD ["/bin/bash"]
