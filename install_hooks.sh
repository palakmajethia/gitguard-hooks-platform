#!/usr/bin/env bash
# =============================================================================
# GitGuard – install_hooks.sh
# =============================================================================
# Installs all GitGuard hooks into the local .git/hooks/ directory.
#
# What it does:
#   1. Verifies this is a valid Git repository
#   2. Creates symlinks (preferred) from .git/hooks/ → hooks/
#      Falls back to file copy if symlinks aren't supported
#   3. Makes all hook files executable
#   4. Verifies the installation was successful
#   5. Optionally installs Python dependencies
#
# Usage:
#   chmod +x install_hooks.sh
#   ./install_hooks.sh
#
# To uninstall:
#   ./install_hooks.sh --uninstall
# =============================================================================

set -euo pipefail

# ── Colors ────────────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
RESET='\033[0m'

# ── Config ────────────────────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GIT_HOOKS_DIR="${SCRIPT_DIR}/.git/hooks"
SOURCE_HOOKS_DIR="${SCRIPT_DIR}/hooks"

HOOKS=(
    "pre-commit"
    "commit-msg"
    "pre-push"
)

UNINSTALL=false
if [[ "${1:-}" == "--uninstall" ]]; then
    UNINSTALL=true
fi

# ── Helpers ───────────────────────────────────────────────────────────────────
log_info()    { echo -e "${CYAN}  ℹ  $1${RESET}"; }
log_success() { echo -e "${GREEN}${BOLD}  ✔  $1${RESET}"; }
log_warn()    { echo -e "${YELLOW}  ⚠  $1${RESET}"; }
log_error()   { echo -e "${RED}${BOLD}  ✘  $1${RESET}"; }
log_step()    { echo -e "${CYAN}${BOLD}▶ $1${RESET}"; }

print_banner() {
    echo ""
    echo -e "${CYAN}${BOLD}╔══════════════════════════════════════════════════════════╗${RESET}"
    echo -e "${CYAN}${BOLD}║           GitGuard  ›  Hook Installer                    ║${RESET}"
    echo -e "${CYAN}${BOLD}╚══════════════════════════════════════════════════════════╝${RESET}"
    echo ""
}

# ── Uninstall mode ────────────────────────────────────────────────────────────
uninstall_hooks() {
    echo ""
    log_step "Uninstalling GitGuard hooks..."
    echo ""

    for hook in "${HOOKS[@]}"; do
        TARGET="${GIT_HOOKS_DIR}/${hook}"
        if [[ -L "${TARGET}" ]] || [[ -f "${TARGET}" ]]; then
            rm -f "${TARGET}"
            log_success "Removed: .git/hooks/${hook}"
        else
            log_warn "Not found (skipping): .git/hooks/${hook}"
        fi
    done

    echo ""
    log_success "GitGuard hooks uninstalled."
    echo ""
}

# ── Install mode ──────────────────────────────────────────────────────────────
install_hooks() {
    # ── Step 1: Verify Git repo ───────────────────────────────────────────
    log_step "Step 1/5 – Verifying Git repository..."

    if [[ ! -d "${SCRIPT_DIR}/.git" ]]; then
        log_error "Not a Git repository: ${SCRIPT_DIR}"
        log_warn "Run: git init"
        exit 1
    fi
    log_success "Git repository found."
    echo ""

    # ── Step 2: Verify source hooks/ directory ────────────────────────────
    log_step "Step 2/5 – Verifying source hooks directory..."

    if [[ ! -d "${SOURCE_HOOKS_DIR}" ]]; then
        log_error "Source hooks/ directory not found at: ${SOURCE_HOOKS_DIR}"
        log_warn "Make sure you're running this script from the project root."
        exit 1
    fi

    for hook in "${HOOKS[@]}"; do
        if [[ ! -f "${SOURCE_HOOKS_DIR}/${hook}" ]]; then
            log_error "Missing hook file: hooks/${hook}"
            exit 1
        fi
    done
    log_success "All hook source files found."
    echo ""

    # ── Step 3: Make hook scripts executable ──────────────────────────────
    log_step "Step 3/5 – Setting execute permissions..."

    chmod +x "${SOURCE_HOOKS_DIR}/pre-commit"
    chmod +x "${SOURCE_HOOKS_DIR}/commit-msg"
    chmod +x "${SOURCE_HOOKS_DIR}/pre-push"
    log_success "Hook scripts are now executable."
    echo ""

    # ── Step 4: Create symlinks in .git/hooks/ ────────────────────────────
    log_step "Step 4/5 – Installing hooks into .git/hooks/..."
    echo ""

    mkdir -p "${GIT_HOOKS_DIR}"

    for hook in "${HOOKS[@]}"; do
        SOURCE="${SOURCE_HOOKS_DIR}/${hook}"
        TARGET="${GIT_HOOKS_DIR}/${hook}"

        # Back up any existing hook
        if [[ -f "${TARGET}" ]] && [[ ! -L "${TARGET}" ]]; then
            BACKUP="${TARGET}.gitguard.bak"
            mv "${TARGET}" "${BACKUP}"
            log_warn "Backed up existing hook: .git/hooks/${hook} → ${hook}.gitguard.bak"
        fi

        # Remove old symlink if present
        if [[ -L "${TARGET}" ]]; then
            rm -f "${TARGET}"
        fi

        # Try to create symlink (preferred — keeps hooks in sync with source)
        if ln -s "${SOURCE}" "${TARGET}" 2>/dev/null; then
            log_success "Symlinked: .git/hooks/${hook} → hooks/${hook}"
        else
            # Fallback: copy the file (e.g. on Windows without Developer Mode)
            cp "${SOURCE}" "${TARGET}"
            chmod +x "${TARGET}"
            log_warn "Copied (symlink unsupported): .git/hooks/${hook}"
        fi
    done

    echo ""

    # ── Step 5: Verify installation ───────────────────────────────────────
    log_step "Step 5/5 – Verifying installation..."
    echo ""

    ALL_OK=true
    for hook in "${HOOKS[@]}"; do
        TARGET="${GIT_HOOKS_DIR}/${hook}"
        if [[ -x "${TARGET}" ]]; then
            if [[ -L "${TARGET}" ]]; then
                log_success "${hook}  [symlink → hooks/${hook}]  executable ✔"
            else
                log_success "${hook}  [copy]  executable ✔"
            fi
        else
            log_error "${hook}  NOT installed or not executable"
            ALL_OK=false
        fi
    done

    echo ""

    # ── Python deps ───────────────────────────────────────────────────────
    if [[ -f "${SCRIPT_DIR}/requirements.txt" ]]; then
        log_info "Installing Python dependencies..."
        if command -v pip3 &>/dev/null; then
            pip3 install -r "${SCRIPT_DIR}/requirements.txt" -q && \
                log_success "Python dependencies installed." || \
                log_warn "pip3 install had issues. Check requirements.txt."
        elif command -v pip &>/dev/null; then
            pip install -r "${SCRIPT_DIR}/requirements.txt" -q && \
                log_success "Python dependencies installed." || \
                log_warn "pip install had issues. Check requirements.txt."
        else
            log_warn "pip not found. Install manually: pip install -r requirements.txt"
        fi
        echo ""
    fi

    # ── Final message ─────────────────────────────────────────────────────
    if [[ "${ALL_OK}" == true ]]; then
        echo -e "${GREEN}${BOLD}╔══════════════════════════════════════════════════════════╗${RESET}"
        echo -e "${GREEN}${BOLD}║   ✔  GitGuard hooks installed successfully!               ║${RESET}"
        echo -e "${GREEN}${BOLD}╚══════════════════════════════════════════════════════════╝${RESET}"
        echo ""
        echo -e "  Hooks active:"
        echo -e "${GREEN}    ✔  pre-commit  → file size + secret scan${RESET}"
        echo -e "${GREEN}    ✔  commit-msg  → conventional commits format${RESET}"
        echo -e "${GREEN}    ✔  pre-push    → pytest test suite${RESET}"
        echo ""
        echo -e "  To uninstall: ${CYAN}./install_hooks.sh --uninstall${RESET}"
        echo ""
    else
        log_error "Some hooks failed to install. Review errors above."
        exit 1
    fi
}

# ── Main ──────────────────────────────────────────────────────────────────────
print_banner

if [[ "${UNINSTALL}" == true ]]; then
    uninstall_hooks
else
    install_hooks
fi
