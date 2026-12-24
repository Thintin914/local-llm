#!/usr/bin/env python3
"""Conversation log and knowledge-base website for the glasses agent."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import posixpath
import re
import secrets
import shlex
import smtplib
import sqlite3
import string
import subprocess
import tempfile
import threading
import time
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

import yaml


ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = ROOT / "config.yaml"
RUNTIME_KEYS = (
    "host",
    "port",
    "db_path",
    "smtp_secret_path",
    "api_secret_path",
    "gateway_secret_path",
    "smtp_import_path",
    "username",
    "session_ttl_sec",
    "reset_ttl_sec",
    "reset_code_length",
    "reset_max_attempts",
    "login_limit",
    "login_window_sec",
    "forgot_limit",
    "forgot_window_sec",
    "reset_limit",
    "reset_window_sec",
    "max_body_bytes",
    "max_text",
    "context_hours",
    "context_recent",
    "context_chars",
)
RESTART_KEYS = ("host", "port", "db_path")
PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="autocomplete" content="off">
  <meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'">
  <title>Glasses memory</title>
  <style>
    :root { color-scheme: light dark; }
    body { font-family: sans-serif; margin: 0; background: #111; color: #eee; line-height: 1.45; }
    header, main { max-width: 980px; margin: 0 auto; padding: 16px; }
    h1, h2 { margin: 0 0 12px; }
    .row { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 16px; align-items: center; }
    .field { display: flex; flex-direction: column; gap: 6px; margin-bottom: 16px; }
    .field label { font-weight: 600; }
    .field input[type=number], .field input[type=checkbox] { width: auto; }
    .field input:not([type=checkbox]) { width: 100%; }
    input, textarea, select { font: inherit; padding: 8px; }
    input, textarea { width: 100%; box-sizing: border-box; background: #1c1c1c; color: #eee; border: 1px solid #444; }
    input.secret { -webkit-text-security: disc; text-security: disc; }
    select, input[type=number] { width: auto; background: #1c1c1c; color: #eee; border: 1px solid #444; }
    button { background: none; border: 0; color: #8ab4ff; font: inherit; padding: 0; width: auto; cursor: pointer; text-decoration: none; }
    button:hover:not(:disabled) { text-decoration: underline; }
    button:disabled { opacity: .45; cursor: default; text-decoration: none; }
    .tabs button.active, .pager button.current { text-decoration: underline; }
    .card { border: 1px solid #333; padding: 14px; margin-bottom: 12px; background: #181818; }
    .card-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 8px; }
    .card-head .meta { margin-bottom: 0; flex: 1; min-width: 0; }
    .card-head .actions { margin-top: 0; flex: 0 0 auto; }
    .log-toggle { flex: 0 0 auto; color: #8ab4ff; font-size: 12px; line-height: 1.45; padding: 0; }
    .card-body[hidden] { display: none; }
    .search-bar { display: flex; gap: 0; margin-bottom: 16px; align-items: stretch; }
    .search-bar input { flex: 1; width: auto; min-width: 0; }
    .search-bar button { width: auto; flex: 0 0 auto; }
    .meta { color: #aaa; font-size: 13px; margin-bottom: 8px; }
    .muted { color: #aaa; }
    .label { color: #8ab4ff; font-size: 12px; letter-spacing: .04em; text-transform: uppercase; margin: 8px 0 4px; }
    .text { white-space: pre-wrap; overflow-wrap: anywhere; margin: 0; }
    .title { font-weight: 600; margin-bottom: 6px; }
    .actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
    .actions button { width: auto; }
    .record-action { font-size: 12px; }
    .pager { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin: 12px 0 20px; }
    .tool-params { font-family: monospace; min-height: 88px; }
    .check-row { display: flex; gap: 8px; align-items: center; margin-bottom: 12px; }
    .check-row input { width: auto; }
    .linkish { color: #8ab4ff; }
    .path-link { color: #8ab4ff; text-decoration: underline; font: inherit; padding: 0; }
    a.path-link { color: #8ab4ff; text-decoration: underline; }
    .file-dialog { width: min(860px, 100%); max-height: calc(100vh - 32px); overflow: auto; }
    .file-dialog img:not([hidden]) { display: block; max-width: 100%; max-height: 70vh; margin: 0 0 16px; }
    .file-dialog pre { max-height: 70vh; overflow: auto; margin: 0 0 16px; }
    .file-folder { max-height: 70vh; overflow: auto; margin: 0 0 16px; font-family: monospace; }
    .file-folder div { margin: 0 0 4px; white-space: pre; }
    .file-folder .tree { color: #aaa; }
    .file-path { display: flex; flex-wrap: wrap; gap: 0; align-items: center; margin: 0 0 16px; }
    .file-path .sep { color: #aaa; padding: 0 2px; }
    .ssh-panel { margin-top: 8px; font-size: 12px; }
    .ssh-login { display: grid; grid-template-columns: 72px minmax(0, 1fr) 72px minmax(0, 1fr); gap: 6px 8px; align-items: center; margin-top: 8px; }
    .ssh-login label { color: #8ab4ff; font-size: 12px; letter-spacing: .04em; text-transform: uppercase; }
    .ssh-login input { width: 100%; font-size: 12px; padding: 2px 6px; box-sizing: border-box; }
    .ssh-panel button { font-size: 12px; }
    #sshConnectBtn { grid-column: 1 / -1; justify-self: start; }
    #sshBody[hidden], #sshLogin[hidden], #sshConnected[hidden] { display: none; }
    #sshConnected { display: flex; gap: 8px; align-items: center; margin-top: 8px; }
    .chat-log { min-height: 280px; max-height: 60vh; overflow: auto; border: 1px solid #333; padding: 12px; margin-bottom: 12px; background: #181818; }
    .chat-msg { margin-bottom: 14px; }
    .chat-msg .who { color: #8ab4ff; font-size: 12px; letter-spacing: .04em; text-transform: uppercase; margin-bottom: 4px; }
    .chat-compose button { width: auto; }
    .overlay { position: fixed; inset: 0; background: rgba(0, 0, 0, .72); display: flex; align-items: center; justify-content: center; z-index: 20; padding: 16px; }
    .overlay[hidden] { display: none; }
    .dialog { background: #181818; border: 1px solid #333; padding: 18px; width: min(420px, 100%); }
    .dialog p { margin: 0 0 16px; }
    .dialog .row { margin-bottom: 0; }
    #confirmYes { color: #f5d76e; text-decoration: underline; }
    #status { min-height: 1.2em; }
  </style>
</head>
<body>
  <header>
    <div id="status" class="muted"></div>
  </header>
  <main>
    <section id="setupView" hidden>
      <h2>Create account</h2>
      <div class="card">
        <p class="muted">Set the website username and password. Secrets are entered later in Settings.</p>
        <div class="field"><label for="setupUsername">Username</label><input id="setupUsername" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
        <div class="field"><label for="setupPassword">Password</label><input id="setupPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
        <button id="setupBtn" type="button">Create account</button>
      </div>
    </section>
    <section id="loginView">
      <h2>Login</h2>
      <div class="card">
        <div class="row"><input id="loginUsername" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Username"></div>
        <div class="row"><input id="loginPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Password"></div>
        <div class="row">
          <button id="loginBtn" type="button">Login</button>
          <button id="forgotLink" class="linkish" type="button">Forgot password</button>
        </div>
      </div>
    </section>
    <section id="forgotView" hidden>
      <h2>Reset password</h2>
      <div class="card">
        <p class="muted">A reset code will be sent only to the recovery email saved in Settings.</p>
        <p id="forgotHint" class="muted"></p>
        <div class="row"><button id="sendCodeBtn" type="button">Send code</button></div>
        <div class="row"><input id="resetCode" autocomplete="off" maxlength="12" placeholder="Reset code"></div>
        <div class="row"><input id="resetPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="New password"></div>
        <div class="row">
          <button id="resetBtn" type="button">Reset password</button>
          <button id="backLoginBtn" class="linkish" type="button">Back to login</button>
        </div>
      </div>
    </section>
    <section id="appView" hidden>
      <div class="row">
        <button id="logoutBtn" type="button">Logout</button>
      </div>
      <div class="row tabs">
        <button data-tab="conversations" class="active" type="button">Logs</button>
        <button data-tab="chat" type="button">Chat</button>
        <button data-tab="knowledge" type="button">Knowledge base</button>
        <button data-tab="model" type="button">Model</button>
        <button data-tab="settings" type="button">Settings</button>
      </div>
      <section id="conversationsTab">
        <div class="search-bar">
          <input id="query" autocomplete="off" placeholder="Search logs">
          <button id="searchBtn" type="button">Search</button>
        </div>
        <h2>Logs</h2>
        <p id="conversationSummary" class="muted"></p>
        <div class="pager" id="conversationPagerTop"></div>
        <div id="conversationList"></div>
        <div class="pager" id="conversationPagerBottom"></div>
      </section>
      <section id="chatTab" hidden>
        <h2>Chat</h2>
        <p class="muted">Chat with the local AI. It reads past logs and can use the same tools as the glasses.</p>
        <div id="chatMessages" class="chat-log"><p class="muted">No messages yet.</p></div>
        <div class="field">
          <label for="chatInput">Message</label>
          <textarea id="chatInput" rows="3"></textarea>
        </div>
        <div class="chat-compose">
          <button id="chatSendBtn" type="button">Send</button>
        </div>
      </section>
      <section id="knowledgeTab" hidden>
        <h2>Add knowledge</h2>
        <div class="card">
          <div class="row"><input id="topic" autocomplete="off" placeholder="Topic, for example DGX Spark"></div>
          <div class="row"><input id="title" autocomplete="off" placeholder="Title"></div>
          <div class="row"><textarea id="content" rows="5" placeholder="Facts the AI should remember about this topic"></textarea></div>
          <div class="row"><input id="tags" autocomplete="off" placeholder="Tags, comma separated"></div>
          <button id="addKnowledge" type="button">Save knowledge</button>
        </div>
        <h2>Saved knowledge</h2>
        <p id="knowledgeSummary" class="muted"></p>
        <div class="pager" id="knowledgePagerTop"></div>
        <div id="knowledgeList"></div>
        <div class="pager" id="knowledgePagerBottom"></div>
      </section>
      <section id="modelTab" hidden>
        <h2>System prompt</h2>
        <div class="card">
          <p class="muted">This prompt is sent to the glasses model before past conversations, knowledge, and the current request.</p>
          <div class="field">
            <label for="modelSystemPrompt">System prompt</label>
            <textarea id="modelSystemPrompt" rows="12"></textarea>
          </div>
        </div>
        <h2>Tools</h2>
        <p class="muted">Each tool lives in its own folder under tools/. Turn tools on or off, and edit the description and parameters the model sees.</p>
        <div class="card">
          <div class="field">
            <label for="importToolZip">Tool zip file</label>
            <input id="importToolZip" type="file" accept=".zip,application/zip">
          </div>
          <p class="muted">Choose a .zip from this computer. The website unzips it and places the tool folder in tools/.</p>
          <button id="importToolBtn" type="button">Import tool folder</button>
        </div>
        <div id="modelTools"></div>
        <h2>Glasses agent settings</h2>
        <div class="card">
          <div class="field"><label for="modelReplyChars">Spoken reply length</label><input id="modelReplyChars" type="number" min="50" max="2000"></div>
          <div class="field"><label for="modelToolRounds">Max tool rounds</label><input id="modelToolRounds" type="number" min="1" max="10"></div>
          <div class="field"><label for="modelCommandTimeout">Command timeout (seconds)</label><input id="modelCommandTimeout" type="number" min="1" max="120"></div>
          <div class="field"><label for="modelReplyBudget">Reply time budget (seconds)</label><input id="modelReplyBudget" type="number" min="5" max="120"></div>
          <div class="field"><label for="modelTemperature">Temperature</label><input id="modelTemperature" type="number" min="0" max="2" step="0.1"></div>
          <div class="field"><label for="modelMaxTokens">Max tokens</label><input id="modelMaxTokens" type="number" min="32" max="4096"></div>
          <div class="field"><label for="modelContextChars">Past chat and knowledge length</label><input id="modelContextChars" type="number" min="500" max="20000"></div>
          <p class="muted">These glasses agent settings apply on the next request.</p>
        </div>
        <h2>Gateway model settings</h2>
        <div class="card">
          <p class="muted">These settings are used by the local model gateway. Model path, context size, and dtype changes need a gateway restart.</p>
          <div class="field"><label for="modelId">Model ID</label><input id="modelId" autocomplete="off"></div>
          <div class="field"><label for="modelAliases">Model aliases</label><input id="modelAliases" autocomplete="off"></div>
          <p class="muted">Separate aliases with commas.</p>
          <div class="field"><label for="modelPath">Model path</label><input id="modelPath" autocomplete="off"></div>
          <div class="field"><label for="modelDtype">Data type</label><input id="modelDtype" autocomplete="off"></div>
          <div class="field"><label for="modelContextSize">Context size</label><input id="modelContextSize" type="number" min="512" max="131072"></div>
          <div class="field"><label for="gatewayTemperature">Gateway temperature</label><input id="gatewayTemperature" type="number" min="0" max="2" step="0.1"></div>
          <div class="field"><label for="gatewayMaxTokens">Gateway max tokens</label><input id="gatewayMaxTokens" type="number" min="32" max="8192"></div>
          <div class="check-row"><input id="modelThinking" type="checkbox"><label for="modelThinking">Enable thinking</label></div>
          <button id="saveModelBtn" type="button">Save model settings</button>
        </div>
      </section>
      <section id="settingsTab" hidden>
        <h2>Log retention</h2>
        <div class="card">
          <p class="muted">Conversation logs older than the retention period, or beyond the size limit, are deleted automatically. Knowledge notes are kept.</p>
          <div class="field">
            <label for="retentionDays">Retention period (days)</label>
            <input id="retentionDays" type="number" min="0" step="1" value="0">
          </div>
          <p class="muted">Use 0 to keep logs with no time limit.</p>
          <div class="field">
            <label for="maxSizeMb">Size limit (MB)</label>
            <input id="maxSizeMb" type="number" min="0" step="0.1" value="0">
          </div>
          <p class="muted">Use 0 to keep logs with no size limit. When the stored logs exceed this size, the oldest conversations are deleted.</p>
          <p id="usageText" class="muted"></p>
          <button id="saveSettings" type="button">Save settings</button>
        </div>
        <h2>AI log reading</h2>
        <div class="card">
          <p class="muted">These settings control how the glasses AI reads conversation logs from this logging server.</p>
          <div class="field">
            <label for="contextHours">How recent (hours)</label>
            <input id="contextHours" type="number" min="0" step="1" value="0">
          </div>
          <p class="muted">The AI only reads logs from this many hours ago. Use 0 to read logs of any age.</p>
          <div class="field">
            <label for="contextRecent">How many logs</label>
            <input id="contextRecent" type="number" min="1" max="50" step="1" value="8">
          </div>
          <p class="muted">The AI reads at most this many of the newest matching logs.</p>
          <button id="saveMemoryBtn" type="button">Save AI log reading</button>
        </div>
        <h2>Account</h2>
        <div class="card">
          <div class="field"><label for="accountUsername">Username</label><input id="accountUsername" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <button id="saveUsername" type="button">Save username</button>
        </div>
        <div class="card">
          <p class="muted">Forgot password sends the reset code only to this recovery email.</p>
          <div class="field"><label for="accountEmail">Recovery email</label><input id="accountEmail" type="email" autocomplete="off"></div>
          <button id="saveEmail" type="button">Save recovery email</button>
        </div>
        <div class="card">
          <div class="field"><label for="currentPassword">Current password</label><input id="currentPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <div class="field"><label for="newPassword">New password</label><input id="newPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <button id="changePassword" type="button">Reset password</button>
        </div>
        <h2>API keys</h2>
        <div class="card">
          <p class="muted">These keys stay on this server. Leave a field blank to keep the current value.</p>
          <div class="field"><label for="gatewayApiKey">Gateway API key</label><input id="gatewayApiKey" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <div class="field"><label for="loggingApiSecret">Logging API secret</label><input id="loggingApiSecret" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <button id="saveSecretsBtn" type="button">Save API keys</button>
        </div>
        <h2>SMTP server</h2>
        <div class="card">
          <p class="muted">Used to send the reset code. Update this after login if the SMTP login or authorization code stops working.</p>
          <div class="field"><label for="smtpHost">SMTP host</label><input id="smtpHost" type="text" autocomplete="off"></div>
          <div class="field"><label for="smtpPort">SMTP port</label><input id="smtpPort" type="number" min="1" max="65535"></div>
          <div class="field"><label for="smtpUser">SMTP username</label><input id="smtpUser" type="text" autocomplete="off"></div>
          <div class="field"><label for="smtpPassword">SMTP password or authorization code</label><input id="smtpPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false"></div>
          <div class="field"><label for="smtpFrom">From email</label><input id="smtpFrom" type="email" autocomplete="off"></div>
          <div class="field"><label for="smtpSsl">Use SSL</label><input id="smtpSsl" type="checkbox"></div>
          <p class="muted">Leave the SMTP password blank to keep the current one.</p>
          <button id="saveSmtpBtn" type="button">Save SMTP</button>
        </div>
        <h2>Server paths and constants</h2>
        <div class="card">
          <p class="muted">Relative paths are resolved from the project folder, so this website can be copied to another server.</p>
          <div class="field"><label for="cfgHost">Listen host</label><input id="cfgHost" autocomplete="off"></div>
          <div class="field"><label for="cfgPort">Listen port</label><input id="cfgPort" type="number" min="1" max="65535"></div>
          <div class="field"><label for="cfgDbPath">Database file path</label><input id="cfgDbPath" autocomplete="off"></div>
          <div class="field"><label for="cfgSmtpSecretPath">SMTP secret file path</label><input id="cfgSmtpSecretPath" autocomplete="off"></div>
          <div class="field"><label for="cfgApiSecretPath">Logging API secret file path</label><input id="cfgApiSecretPath" autocomplete="off"></div>
          <div class="field"><label for="cfgGatewaySecretPath">Gateway API key file path</label><input id="cfgGatewaySecretPath" autocomplete="off"></div>
          <div class="field"><label for="cfgSmtpImportPath">Optional SMTP import JSON path</label><input id="cfgSmtpImportPath" autocomplete="off"></div>
          <div class="field"><label for="cfgSessionTtl">Session lifetime (seconds)</label><input id="cfgSessionTtl" type="number" min="60"></div>
          <div class="field"><label for="cfgResetTtl">Reset code lifetime (seconds)</label><input id="cfgResetTtl" type="number" min="60"></div>
          <div class="field"><label for="cfgResetCodeLength">Reset code length</label><input id="cfgResetCodeLength" type="number" min="4" max="12"></div>
          <div class="field"><label for="cfgResetMaxAttempts">Reset code max attempts</label><input id="cfgResetMaxAttempts" type="number" min="1"></div>
          <div class="field"><label for="cfgLoginLimit">Login attempt limit</label><input id="cfgLoginLimit" type="number" min="1"></div>
          <div class="field"><label for="cfgLoginWindow">Login window (seconds)</label><input id="cfgLoginWindow" type="number" min="1"></div>
          <div class="field"><label for="cfgForgotLimit">Forgot password limit</label><input id="cfgForgotLimit" type="number" min="1"></div>
          <div class="field"><label for="cfgForgotWindow">Forgot password window (seconds)</label><input id="cfgForgotWindow" type="number" min="1"></div>
          <div class="field"><label for="cfgResetLimit">Reset attempt limit</label><input id="cfgResetLimit" type="number" min="1"></div>
          <div class="field"><label for="cfgResetWindow">Reset window (seconds)</label><input id="cfgResetWindow" type="number" min="1"></div>
          <div class="field"><label for="cfgMaxBody">Max request bytes</label><input id="cfgMaxBody" type="number" min="1024"></div>
          <div class="field"><label for="cfgMaxText">Max text length</label><input id="cfgMaxText" type="number" min="100"></div>
          <p class="muted">Host, port, and database path changes need a website restart.</p>
          <button id="saveRuntimeBtn" type="button">Save paths and constants</button>
        </div>
      </section>
    </section>
  </main>
  <div id="confirmOverlay" class="overlay" hidden>
    <div class="dialog" role="dialog" aria-modal="true" aria-labelledby="confirmMessage">
      <p id="confirmMessage"></p>
      <div class="row">
        <button id="confirmYes" type="button">Delete</button>
        <button id="confirmNo" type="button">Cancel</button>
      </div>
    </div>
  </div>
  <div id="fileOverlay" class="overlay" hidden>
    <div class="dialog file-dialog" role="dialog" aria-modal="true" aria-labelledby="filePath">
      <div id="filePath" class="file-path meta"></div>
      <pre id="fileText" class="text" hidden></pre>
      <img id="fileImage" hidden alt="">
      <div id="fileFolder" class="file-folder" hidden></div>
      <p id="fileError" class="muted" hidden></p>
      <div id="sshPanel" class="ssh-panel">
        <button id="sshToggleBtn" type="button">SSH</button>
        <div id="sshBody" hidden>
          <div id="sshLogin" class="ssh-login">
            <label for="sshHost">Host</label>
            <input id="sshHost" autocomplete="off" autocapitalize="off" spellcheck="false">
            <label for="sshPort">Port</label>
            <input id="sshPort" type="number" min="1" max="65535" value="22">
            <label for="sshUser">Username</label>
            <input id="sshUser" autocomplete="off" autocapitalize="off" spellcheck="false">
            <label for="sshPassword">Password</label>
            <input id="sshPassword" class="secret" type="text" autocomplete="off" autocapitalize="off" spellcheck="false">
            <button id="sshConnectBtn" type="button">Connect</button>
          </div>
          <div id="sshConnected" hidden>
            <span id="sshStatus" class="muted"></span>
            <button id="sshDisconnectBtn" type="button">Disconnect</button>
          </div>
        </div>
      </div>
      <div class="row">
        <button id="fileClose" type="button">Close</button>
      </div>
    </div>
  </div>
  <script>
    localStorage.removeItem("glassesMemoryToken");
    localStorage.removeItem("glassesMemoryPassword");
    sessionStorage.clear();
    let sessionToken = "";
    function maskSecrets() {
      const masked = CSS.supports("-webkit-text-security", "disc") || CSS.supports("text-security", "disc");
      document.querySelectorAll("input.secret").forEach(el => {
        el.setAttribute("autocomplete", "off");
        el.setAttribute("autocapitalize", "off");
        el.spellcheck = false;
        el.type = masked ? "text" : "password";
      });
    }
    const state = {
      conversations: { page: 1, pageSize: Number(localStorage.getItem("glassesMemoryConvPageSize") || 10) },
      knowledge: { page: 1, pageSize: Number(localStorage.getItem("glassesMemoryKnowPageSize") || 10) }
    };
    function headers() {
      return sessionToken ? { "Authorization": "Bearer " + sessionToken, "Content-Type": "application/json" } : { "Content-Type": "application/json" };
    }
    async function api(path, options) {
      const response = await fetch(path, Object.assign({ headers: headers() }, options || {}));
      const data = await response.json();
      if (!response.ok) throw new Error(data.message || "Request failed");
      return data;
    }
    async function apiUpload(path, formData) {
      const uploadHeaders = sessionToken ? { "Authorization": "Bearer " + sessionToken } : {};
      const response = await fetch(path, { method: "POST", headers: uploadHeaders, body: formData });
      const data = await response.json();
      if (!response.ok) throw new Error(data.message || "Request failed");
      return data;
    }
    function setStatus(text) { document.getElementById("status").textContent = text || ""; }
    function askConfirm(message, acceptLabel) {
      return new Promise(resolve => {
        const overlay = document.getElementById("confirmOverlay");
        const yes = document.getElementById("confirmYes");
        const no = document.getElementById("confirmNo");
        document.getElementById("confirmMessage").textContent = message;
        yes.textContent = acceptLabel || "Delete";
        overlay.hidden = false;
        function finish(value) {
          overlay.hidden = true;
          yes.onclick = null;
          no.onclick = null;
          overlay.onclick = null;
          document.removeEventListener("keydown", onKey);
          resolve(value);
        }
        function onKey(event) {
          if (event.key === "Escape") finish(false);
          if (event.key === "Enter") finish(true);
        }
        yes.onclick = () => finish(true);
        no.onclick = () => finish(false);
        overlay.onclick = event => {
          if (event.target === overlay) finish(false);
        };
        document.addEventListener("keydown", onKey);
        no.focus();
      });
    }
    const TEXT_FILE_RE = /\.(?:txt|md|py|json|ya?ml|log|csv|html|css|js|xml|ini|cfg|toml|sh)$/i;
    const IMAGE_FILE_RE = /\.(?:png|jpe?g|webp|gif|bmp)$/i;
    function trimPathToken(value) {
      return String(value || "").replace(/^[`"'<({\[]+/, "").replace(/[`"'>)}\],.;:!?。，、]+$/, "");
    }
    function looksLikeFilePath(value) {
      const path = trimPathToken(value);
      if (!path || path.indexOf("://") >= 0) return false;
      if (path.charAt(0) === "/" && path.length > 1) return true;
      return TEXT_FILE_RE.test(path) || IMAGE_FILE_RE.test(path);
    }
    function findFilePaths(text) {
      const value = String(text || "");
      const re = /https?:\/\/[^\s]+|`[^`]+`|(?:\/[^\s`'"<>]+)|(?:\b[\w.@+-]+\.(?:txt|md|py|json|ya?ml|log|csv|html|css|js|xml|ini|cfg|toml|sh|png|jpe?g|webp|gif|bmp)\b)/gi;
      const found = [];
      let match;
      while ((match = re.exec(value))) {
        const raw = match[0];
        if (/^https?:\/\//i.test(raw)) continue;
        const path = trimPathToken(raw.charAt(0) === "`" ? raw.slice(1, -1) : raw);
        if (!looksLikeFilePath(path)) continue;
        const start = match.index + raw.indexOf(path);
        found.push({ path: path, start: start, end: start + path.length });
      }
      return found;
    }
    function collectPathBases(texts) {
      const bases = [];
      (texts || []).forEach(text => {
        findFilePaths(text).forEach(item => {
          if (item.path.charAt(0) !== "/") return;
          bases.push(item.path);
          const slash = item.path.lastIndexOf("/");
          if (slash > 0) bases.push(item.path.slice(0, slash));
        });
      });
      return bases;
    }
    function trimUrlToken(value) {
      return String(value || "").replace(/[.,;:!?。，、*）)\]}>'"]+$/g, "");
    }
    function findUrls(text) {
      const value = String(text || "");
      const re = /https?:\/\/[^\s<>"'`]+/gi;
      const found = [];
      let match;
      while ((match = re.exec(value))) {
        const url = trimUrlToken(match[0]);
        if (!/^https?:\/\//i.test(url)) continue;
        found.push({ kind: "url", url: url, start: match.index, end: match.index + url.length });
      }
      return found;
    }
    function findIps(text) {
      const value = String(text || "");
      const re = /\b(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}\b/g;
      const found = [];
      let match;
      while ((match = re.exec(value))) {
        found.push({ kind: "ip", ip: match[0], start: match.index, end: match.index + match[0].length });
      }
      return found;
    }
    function overlaps(left, right) {
      return left.start < right.end && left.end > right.start;
    }
    function findLinkedItems(text) {
      const urls = findUrls(text);
      const ips = findIps(text).filter(ip => !urls.some(url => overlaps(ip, url)));
      const paths = findFilePaths(text).filter(path => {
        return !urls.some(url => path.start < url.end && path.end > url.start)
          && !ips.some(ip => path.start < ip.end && path.end > ip.start);
      }).map(path => ({ kind: "path", path: path.path, start: path.start, end: path.end }));
      return urls.concat(ips).concat(paths).sort((left, right) => left.start - right.start);
    }
    function displayLogText(text) {
      const value = String(text || "");
      try {
        const parsed = JSON.parse(value);
        if (Array.isArray(parsed)) {
          return parsed.map(item => typeof item === "string" ? item : JSON.stringify(item, null, 2)).join("\n\n");
        }
      } catch (err) {}
      return value.replace(/\\n/g, "\n").replace(/\\t/g, "\t");
    }
    function fillLinkedText(el, text, bases) {
      const value = text || "";
      el.textContent = "";
      const matches = findLinkedItems(value);
      let last = 0;
      matches.forEach(item => {
        if (item.start < last) return;
        if (item.start > last) el.appendChild(document.createTextNode(value.slice(last, item.start)));
        if (item.kind === "url") {
          const link = document.createElement("a");
          link.className = "path-link";
          link.href = item.url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = item.url;
          el.appendChild(link);
        } else if (item.kind === "ip") {
          const link = document.createElement("button");
          link.type = "button";
          link.className = "path-link";
          link.textContent = item.ip;
          link.onclick = () => openSshViewer(item.ip);
          el.appendChild(link);
        } else {
          const link = document.createElement("button");
          link.type = "button";
          link.className = "path-link";
          link.textContent = item.path;
          link.onclick = () => openLocalLogFile(item.path, bases);
          el.appendChild(link);
        }
        last = item.end;
      });
      if (last < value.length) el.appendChild(document.createTextNode(value.slice(last)));
      if (!matches.length) el.textContent = value;
    }
    function closeFileViewer() {
      const overlay = document.getElementById("fileOverlay");
      const image = document.getElementById("fileImage");
      if (image.dataset.url) {
        URL.revokeObjectURL(image.dataset.url);
        image.dataset.url = "";
      }
      image.removeAttribute("src");
      image.alt = "";
      image.hidden = true;
      document.getElementById("fileText").hidden = true;
      document.getElementById("fileFolder").hidden = true;
      document.getElementById("fileFolder").textContent = "";
      document.getElementById("fileError").hidden = true;
      overlay.hidden = true;
    }
    let fileViewerRequest = 0;
    let fileViewerBases = [];
    let fileViewerSsh = null;
    let sshExpanded = false;
    function setSshExpanded(value) {
      sshExpanded = !!value;
      document.getElementById("sshBody").hidden = !sshExpanded;
      document.getElementById("sshToggleBtn").style.textDecoration = sshExpanded ? "underline" : "";
    }
    function sshPayload() {
      return fileViewerSsh && fileViewerSsh.id ? { ssh_id: fileViewerSsh.id } : {};
    }
    function setSshStatus(text) {
      document.getElementById("sshStatus").textContent = text || "";
    }
    function updateSshMode() {
      const connected = !!(fileViewerSsh && fileViewerSsh.id);
      document.getElementById("sshLogin").hidden = connected;
      document.getElementById("sshConnected").hidden = !connected;
      if (connected) setSshExpanded(true);
    }
    function fillSshHost(host) {
      document.getElementById("sshHost").value = host || "";
      document.getElementById("sshPort").value = "22";
      document.getElementById("sshUser").value = "";
      document.getElementById("sshPassword").value = "";
      document.getElementById("sshPassword").placeholder = "";
    }
    function clearFileBody() {
      const image = document.getElementById("fileImage");
      if (image.dataset.url) {
        URL.revokeObjectURL(image.dataset.url);
        image.dataset.url = "";
      }
      image.removeAttribute("src");
      image.alt = "";
      image.hidden = true;
      document.getElementById("fileText").textContent = "";
      document.getElementById("fileText").hidden = true;
      document.getElementById("fileFolder").textContent = "";
      document.getElementById("fileFolder").hidden = true;
      document.getElementById("fileError").textContent = "";
      document.getElementById("fileError").hidden = true;
      document.getElementById("filePath").textContent = "";
    }
    function showFileOverlay() {
      document.getElementById("fileOverlay").hidden = false;
      maskSecrets();
      updateSshMode();
    }
    async function connectSsh() {
      const host = document.getElementById("sshHost").value.trim();
      const username = document.getElementById("sshUser").value.trim();
      const password = document.getElementById("sshPassword").value;
      const port = Number(document.getElementById("sshPort").value || 22);
      if (!host) {
        document.getElementById("fileError").textContent = "Enter a host.";
        document.getElementById("fileError").hidden = false;
        return;
      }
      if (!username) {
        document.getElementById("fileError").textContent = "Enter the ssh username.";
        document.getElementById("fileError").hidden = false;
        document.getElementById("sshUser").focus();
        return;
      }
      if (!password) {
        document.getElementById("fileError").textContent = "Enter the ssh password.";
        document.getElementById("fileError").hidden = false;
        document.getElementById("sshPassword").focus();
        return;
      }
      document.getElementById("fileError").hidden = true;
      try {
        const data = await api("/api/ssh/connect", {
          method: "POST",
          body: JSON.stringify({
            host: host,
            username: username,
            password: password,
            port: port
          })
        });
        dropSshSession();
        fileViewerSsh = { id: data.ssh_id, host: data.host, username: data.username };
        document.getElementById("sshPassword").value = "";
        document.getElementById("sshHost").value = data.host || host;
        document.getElementById("sshUser").value = data.username || username;
        setSshStatus((data.username || username) + "@" + (data.host || host));
        updateSshMode();
        await openLogFile("/", fileViewerBases);
      } catch (err) {
        fileViewerSsh = null;
        updateSshMode();
        document.getElementById("fileError").textContent = err.message;
        document.getElementById("fileError").hidden = false;
      }
    }
    async function disconnectSsh() {
      dropSshSession();
      setSshStatus("");
      updateSshMode();
      clearFileBody();
    }
    async function openSshViewer(host) {
      const requestId = ++fileViewerRequest;
      dropSshSession();
      closeFileViewer();
      clearFileBody();
      fillSshHost(host);
      updateSshMode();
      setSshExpanded(true);
      showFileOverlay();
      if (requestId !== fileViewerRequest) return;
      if (host) document.getElementById("sshUser").focus();
      else document.getElementById("sshHost").focus();
    }
    function dropSshSession() {
      const sshId = fileViewerSsh && fileViewerSsh.id;
      fileViewerSsh = null;
      if (sshId) {
        api("/api/ssh/disconnect", { method: "POST", body: JSON.stringify({ ssh_id: sshId }) }).catch(() => {});
      }
    }
    async function openLocalLogFile(path, bases) {
      dropSshSession();
      setSshStatus("");
      await openLogFile(path, bases);
    }
    function parentDir(path) {
      const value = String(path || "").replace(/\/+$/, "");
      if (!value || value === "/") return "";
      const slash = value.lastIndexOf("/");
      if (slash <= 0) return value.charAt(0) === "/" ? "/" : "";
      return value.slice(0, slash);
    }
    function renderFilePath(path, bases) {
      const pathEl = document.getElementById("filePath");
      const value = String(path || "");
      pathEl.textContent = "";
      if (!value) return;
      if (fileViewerSsh && fileViewerSsh.host) {
        const host = document.createElement("button");
        host.type = "button";
        host.className = "path-link";
        host.textContent = fileViewerSsh.host;
        host.onclick = () => openLogFile("/", bases);
        pathEl.appendChild(host);
        const hostSep = document.createElement("span");
        hostSep.className = "sep";
        hostSep.textContent = ":";
        pathEl.appendChild(hostSep);
      }
      const parts = value.split("/").filter(Boolean);
      if (value.charAt(0) === "/") {
        const root = document.createElement("button");
        root.type = "button";
        root.className = "path-link";
        root.textContent = "/";
        root.onclick = () => openLogFile("/", bases);
        pathEl.appendChild(root);
      }
      let current = value.charAt(0) === "/" ? "" : ".";
      parts.forEach((part, index) => {
        if (index > 0) {
          const sep = document.createElement("span");
          sep.className = "sep";
          sep.textContent = "/";
          pathEl.appendChild(sep);
        }
        current = current === "." ? part : (current + "/" + part);
        const target = current;
        if (index === parts.length - 1) {
          const last = document.createElement("span");
          last.textContent = part;
          pathEl.appendChild(last);
        } else {
          const link = document.createElement("button");
          link.type = "button";
          link.className = "path-link";
          link.textContent = part;
          link.onclick = () => openLogFile(target, bases);
          pathEl.appendChild(link);
        }
      });
    }
    function renderFolderEntries(folderPath, entries, bases, truncated, currentName) {
      const folder = document.getElementById("fileFolder");
      folder.textContent = "";
      const rows = [];
      const parent = parentDir(folderPath);
      if (parent) rows.push({ name: "..", kind: "dir", path: parent });
      (entries || []).forEach(entry => {
        rows.push({
          name: entry.name || "",
          kind: entry.kind || "file",
          path: folderPath.replace(/\/$/, "") + "/" + entry.name
        });
      });
      rows.forEach((entry, index) => {
        const row = document.createElement("div");
        const branch = document.createElement("span");
        branch.className = "tree";
        branch.textContent = (index === rows.length - 1 ? "|_ " : "|- ");
        row.appendChild(branch);
        row.appendChild(document.createTextNode((entry.kind || "file") + " "));
        const link = document.createElement("button");
        link.type = "button";
        link.className = "path-link";
        link.textContent = entry.name || "";
        if (currentName && entry.name === currentName) link.style.textDecoration = "underline";
        link.onclick = () => openLogFile(entry.path, bases);
        row.appendChild(link);
        folder.appendChild(row);
      });
      if (truncated) {
        const more = document.createElement("div");
        more.className = "muted";
        more.textContent = "More entries are not shown.";
        folder.appendChild(more);
      }
      if (!rows.length) {
        const empty = document.createElement("div");
        empty.className = "muted";
        empty.textContent = "This folder is empty.";
        folder.appendChild(empty);
      }
      folder.hidden = false;
    }
    async function loadParentFolder(filePath, bases, requestId, currentName) {
      const parent = parentDir(filePath);
      if (!parent) return;
      const response = await fetch("/api/file", {
        method: "POST",
        headers: headers(),
        body: JSON.stringify(Object.assign({ path: parent, bases: bases || [] }, sshPayload()))
      });
      if (requestId !== fileViewerRequest) return;
      if (!response.ok) return;
      const data = await response.json();
      if (requestId !== fileViewerRequest) return;
      if (data.kind === "folder") {
        renderFolderEntries(data.path || parent, data.entries || [], bases, data.truncated, currentName);
      }
    }
    async function openLogFile(path, bases) {
      const overlay = document.getElementById("fileOverlay");
      const textEl = document.getElementById("fileText");
      const image = document.getElementById("fileImage");
      const errorEl = document.getElementById("fileError");
      const requestId = ++fileViewerRequest;
      fileViewerBases = bases || fileViewerBases || [];
      closeFileViewer();
      renderFilePath(path, fileViewerBases);
      showFileOverlay();
      try {
        const response = await fetch("/api/file", {
          method: "POST",
          headers: headers(),
          body: JSON.stringify(Object.assign({ path: path, bases: fileViewerBases }, sshPayload()))
        });
        if (requestId !== fileViewerRequest) return;
        const type = response.headers.get("Content-Type") || "";
        if (!response.ok) {
          const data = await response.json();
          throw new Error(data.message || "Could not open file");
        }
        if (type.indexOf("image/") === 0) {
          const blob = await response.blob();
          if (requestId !== fileViewerRequest) return;
          const resolved = response.headers.get("X-File-Path") || path;
          const url = URL.createObjectURL(blob);
          image.dataset.url = url;
          image.src = url;
          image.alt = resolved;
          image.hidden = false;
          textEl.hidden = true;
          renderFilePath(resolved, fileViewerBases);
          await loadParentFolder(resolved, fileViewerBases, requestId, resolved.split("/").pop());
          return;
        }
        const data = await response.json();
        if (requestId !== fileViewerRequest) return;
        const resolved = data.path || path;
        renderFilePath(resolved, fileViewerBases);
        if (data.kind === "text") {
          textEl.textContent = data.text || "";
          textEl.hidden = false;
          image.hidden = true;
          await loadParentFolder(resolved, fileViewerBases, requestId, resolved.split("/").pop());
          return;
        }
        if (data.kind === "folder") {
          image.hidden = true;
          textEl.hidden = true;
          renderFolderEntries(resolved, data.entries || [], fileViewerBases, data.truncated, "");
          return;
        }
        throw new Error(data.message || "Could not open file");
      } catch (err) {
        if (requestId !== fileViewerRequest) return;
        errorEl.textContent = err.message;
        errorEl.hidden = false;
      }
    }
    function closeSshViewer() {
      fileViewerRequest += 1;
      dropSshSession();
      document.getElementById("sshPassword").value = "";
      setSshStatus("");
      setSshExpanded(false);
      updateSshMode();
      closeFileViewer();
    }
    document.getElementById("fileClose").onclick = () => {
      closeSshViewer();
    };
    document.getElementById("sshToggleBtn").onclick = () => {
      setSshExpanded(!sshExpanded);
    };
    document.getElementById("sshConnectBtn").onclick = () => connectSsh();
    document.getElementById("sshDisconnectBtn").onclick = () => disconnectSsh();
    ["sshHost", "sshPort", "sshUser", "sshPassword"].forEach(id => {
      document.getElementById(id).addEventListener("keydown", event => {
        if (event.key === "Enter") {
          event.preventDefault();
          connectSsh();
        }
      });
    });
    document.getElementById("fileOverlay").onclick = event => {
      if (event.target === document.getElementById("fileOverlay")) {
        closeSshViewer();
      }
    };
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && !document.getElementById("fileOverlay").hidden) {
        closeSshViewer();
      }
    });
    function showView(name) {
      document.getElementById("setupView").hidden = name !== "setup";
      document.getElementById("loginView").hidden = name !== "login";
      document.getElementById("forgotView").hidden = name !== "forgot";
      document.getElementById("appView").hidden = name !== "app";
    }
    async function loadSetupState() {
      try {
        const data = await api("/api/setup");
        showView(data.needs_setup ? "setup" : "login");
      } catch (err) {
        showView("login");
      }
    }
    function clearSecrets() {
      ["loginUsername", "loginPassword", "resetPassword", "currentPassword", "newPassword", "smtpPassword", "setupUsername", "setupPassword", "gatewayApiKey", "loggingApiSecret", "sshPassword"].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.value = "";
      });
    }
    async function loadSecrets() {
      const data = await api("/api/secrets");
      document.getElementById("gatewayApiKey").value = "";
      document.getElementById("loggingApiSecret").value = "";
      document.getElementById("gatewayApiKey").placeholder = data.gateway_api_key_set ? "Saved" : "";
      document.getElementById("loggingApiSecret").placeholder = data.logging_api_secret_set ? "Saved" : "";
    }
    async function loadSmtp() {
      const data = await api("/api/smtp");
      document.getElementById("smtpHost").value = data.host || "";
      document.getElementById("smtpPort").value = data.port || "";
      document.getElementById("smtpUser").value = data.username || "";
      document.getElementById("smtpFrom").value = data.from_addr || "";
      document.getElementById("smtpSsl").checked = data.use_ssl !== false;
      document.getElementById("smtpPassword").value = "";
    }
    async function loadRuntime() {
      const data = await api("/api/runtime");
      document.getElementById("cfgHost").value = data.host || "";
      document.getElementById("cfgPort").value = data.port || "";
      document.getElementById("cfgDbPath").value = data.db_path || "";
      document.getElementById("cfgSmtpSecretPath").value = data.smtp_secret_path || "";
      document.getElementById("cfgApiSecretPath").value = data.api_secret_path || "";
      document.getElementById("cfgGatewaySecretPath").value = data.gateway_secret_path || "";
      document.getElementById("cfgSmtpImportPath").value = data.smtp_import_path || "";
      document.getElementById("cfgSessionTtl").value = data.session_ttl_sec || "";
      document.getElementById("cfgResetTtl").value = data.reset_ttl_sec || "";
      document.getElementById("cfgResetCodeLength").value = data.reset_code_length || "";
      document.getElementById("cfgResetMaxAttempts").value = data.reset_max_attempts || "";
      document.getElementById("cfgLoginLimit").value = data.login_limit || "";
      document.getElementById("cfgLoginWindow").value = data.login_window_sec || "";
      document.getElementById("cfgForgotLimit").value = data.forgot_limit || "";
      document.getElementById("cfgForgotWindow").value = data.forgot_window_sec || "";
      document.getElementById("cfgResetLimit").value = data.reset_limit || "";
      document.getElementById("cfgResetWindow").value = data.reset_window_sec || "";
      document.getElementById("cfgMaxBody").value = data.max_body_bytes || "";
      document.getElementById("cfgMaxText").value = data.max_text || "";
    }
    function block(label, text, bases) {
      const wrap = document.createElement("div");
      const heading = document.createElement("div");
      heading.className = "label";
      heading.textContent = label;
      const body = document.createElement("p");
      body.className = "text";
      fillLinkedText(body, text || "", bases || collectPathBases([text || ""]));
      wrap.appendChild(heading);
      wrap.appendChild(body);
      return wrap;
    }
    function card(meta, actions) {
      const el = document.createElement("div");
      el.className = "card";
      const head = document.createElement("div");
      head.className = "card-head";
      const metaEl = document.createElement("div");
      metaEl.className = "meta";
      metaEl.textContent = meta;
      head.appendChild(metaEl);
      if (actions && actions.length) head.appendChild(actionRow(actions));
      el.appendChild(head);
      return el;
    }
    function labeledField(labelText, value, multiline) {
      const field = document.createElement("div");
      field.className = "field";
      const label = document.createElement("label");
      label.textContent = labelText;
      const input = document.createElement(multiline ? "textarea" : "input");
      if (multiline) input.rows = 5;
      else input.type = "text";
      input.autocomplete = "off";
      input.value = value || "";
      field.appendChild(label);
      field.appendChild(input);
      return { field: field, input: input };
    }
    function actionRow(buttons) {
      const row = document.createElement("div");
      row.className = "actions";
      buttons.forEach(button => row.appendChild(button));
      return row;
    }
    function actionButton(text, onClick) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = text;
      button.onclick = onClick;
      return button;
    }
    function actionLink(text, onClick) {
      const link = document.createElement("button");
      link.type = "button";
      link.className = "record-action";
      link.textContent = text;
      link.onclick = onClick;
      return link;
    }
    function formatBytes(bytes) {
      if (bytes < 1024) return bytes + " B";
      if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
      return (bytes / (1024 * 1024)).toFixed(2) + " MB";
    }
    function renderPager(kind, data) {
      const current = state[kind];
      const totalPages = Math.max(1, data.total_pages || 1);
      current.page = Math.min(current.page, totalPages);
      ["Top", "Bottom"].forEach(suffix => {
        const prefix = kind === "conversations" ? "conversation" : kind;
        const pager = document.getElementById(prefix + "Pager" + suffix);
        pager.innerHTML = "";
        const sizeLabel = document.createElement("label");
        sizeLabel.textContent = "Page";
        const sizeSelect = document.createElement("select");
        [5, 10, 20, 50, 100].forEach(value => {
          const option = document.createElement("option");
          option.value = String(value);
          option.textContent = String(value);
          if (value === current.pageSize) option.selected = true;
          sizeSelect.appendChild(option);
        });
        if (![5, 10, 20, 50, 100].includes(current.pageSize)) {
          const option = document.createElement("option");
          option.value = String(current.pageSize);
          option.textContent = String(current.pageSize);
          option.selected = true;
          sizeSelect.appendChild(option);
        }
        const custom = document.createElement("input");
        custom.type = "number";
        custom.min = "1";
        custom.max = "100";
        custom.placeholder = "Custom";
        custom.title = "Custom logs per page";
        sizeSelect.onchange = () => {
          current.pageSize = Number(sizeSelect.value);
          current.page = 1;
          localStorage.setItem(kind === "conversations" ? "glassesMemoryConvPageSize" : "glassesMemoryKnowPageSize", String(current.pageSize));
          loadAll();
        };
        custom.onchange = () => {
          const value = Math.min(100, Math.max(1, Number(custom.value) || current.pageSize));
          current.pageSize = value;
          current.page = 1;
          localStorage.setItem(kind === "conversations" ? "glassesMemoryConvPageSize" : "glassesMemoryKnowPageSize", String(current.pageSize));
          loadAll();
        };
        pager.appendChild(sizeLabel);
        pager.appendChild(sizeSelect);
        pager.appendChild(custom);
        const prev = document.createElement("button");
        prev.textContent = "Previous";
        prev.disabled = current.page <= 1;
        prev.onclick = () => { current.page -= 1; loadAll(); };
        pager.appendChild(prev);
        const start = Math.max(1, current.page - 2);
        const end = Math.min(totalPages, start + 4);
        for (let page = start; page <= end; page += 1) {
          const button = document.createElement("button");
          button.textContent = String(page);
          if (page === current.page) button.className = "current";
          button.onclick = () => { current.page = page; loadAll(); };
          pager.appendChild(button);
        }
        const next = document.createElement("button");
        next.textContent = "Next";
        next.disabled = current.page >= totalPages;
        next.onclick = () => { current.page += 1; loadAll(); };
        pager.appendChild(next);
        const info = document.createElement("span");
        info.className = "muted";
        info.textContent = "Page " + current.page + " of " + totalPages;
        pager.appendChild(info);
      });
    }
    function pageQuery(kind) {
      const current = state[kind];
      const params = new URLSearchParams({
        page: String(current.page),
        page_size: String(current.pageSize)
      });
      if (kind === "conversations") {
        const query = document.getElementById("query").value.trim();
        if (query) params.set("q", query);
      }
      return params.toString();
    }
    async function loadConversations() {
      const query = document.getElementById("query").value.trim();
      const data = query
        ? await api("/api/conversations/search", {
            method: "POST",
            body: JSON.stringify({
              q: query,
              page: state.conversations.page,
              page_size: state.conversations.pageSize
            })
          })
        : await api("/api/conversations?" + pageQuery("conversations"));
      const list = document.getElementById("conversationList");
      list.innerHTML = "";
      const rows = data.conversations || [];
      const total = data.total || 0;
      const start = total ? ((data.page - 1) * data.page_size) + 1 : 0;
      const end = Math.min(total, data.page * data.page_size);
      document.getElementById("conversationSummary").textContent = total
        ? ("Showing " + start + "-" + end + " of " + total + " logs")
        : (query ? "No matching logs." : "No logs yet.");
      if (query && data.mode === "ai") {
        document.getElementById("conversationSummary").textContent =
          (total
            ? ("Showing " + start + "-" + end + " of " + total + " logs")
            : "No matching logs.") +
          " · searched with the local AI";
      }
      if (!rows.length) list.innerHTML = "<p class='muted'>" + (query ? "No matching logs." : "No logs yet.") + "</p>";
      rows.forEach(item => {
        list.appendChild(renderConversation(item));
      });
      renderPager("conversations", data);
    }
    function renderConversation(item, editing) {
      const wrap = editing
        ? card((item.created_at || "") + " · " + (item.source || "glasses"))
        : card((item.created_at || "") + " · " + (item.source || "glasses"), [
            actionLink("Edit", () => {
              wrap.replaceWith(renderConversation(item, true));
            }),
            actionLink("Delete", async () => {
              if (!(await askConfirm("Delete this log?"))) return;
              try {
                await api("/api/conversations/" + item.id, { method: "DELETE" });
                setStatus("Log deleted.");
                await loadAll();
              } catch (err) {
                setStatus(err.message);
              }
            })
          ]);
      if (editing) {
        const userField = labeledField("User", item.user_text || "", true);
        const aiField = labeledField("AI", item.assistant_text || "", true);
        const toolsField = labeledField("Tools", displayLogText(item.tools || ""), true);
        wrap.appendChild(userField.field);
        wrap.appendChild(aiField.field);
        wrap.appendChild(toolsField.field);
        wrap.appendChild(actionRow([
          actionButton("Save", async () => {
            try {
              await api("/api/conversations/" + item.id, {
                method: "POST",
                body: JSON.stringify({
                  user_text: userField.input.value,
                  assistant_text: aiField.input.value,
                  tools: toolsField.input.value
                })
              });
              setStatus("Log saved.");
              await loadAll();
            } catch (err) {
              setStatus(err.message);
            }
          }),
          actionButton("Cancel", () => {
            wrap.replaceWith(renderConversation(item, false));
          })
        ]));
        return wrap;
      }
      const toolsText = displayLogText(item.tools || "");
      const bases = collectPathBases([item.user_text || "", item.assistant_text || "", toolsText]);
      wrap.appendChild(block("User", item.user_text || "", bases));
      const body = document.createElement("div");
      body.className = "card-body";
      body.hidden = true;
      body.appendChild(block("AI", item.assistant_text || "", bases));
      if (item.tools) body.appendChild(block("Tools", toolsText, bases));
      wrap.classList.add("collapsed");
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "log-toggle";
      toggle.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-label", "Expand log");
      toggle.textContent = "▶";
      toggle.onclick = () => {
        const open = body.hidden;
        body.hidden = !open;
        wrap.classList.toggle("collapsed", !open);
        toggle.setAttribute("aria-expanded", open ? "true" : "false");
        toggle.setAttribute("aria-label", open ? "Collapse log" : "Expand log");
        toggle.textContent = open ? "▼" : "▶";
      };
      wrap.querySelector(".card-head").insertBefore(toggle, wrap.querySelector(".meta"));
      wrap.appendChild(body);
      return wrap;
    }
    async function loadKnowledge() {
      const query = "";
      const data = await api("/api/knowledge?" + pageQuery("knowledge"));
      const list = document.getElementById("knowledgeList");
      list.innerHTML = "";
      const rows = data.knowledge || [];
      const total = data.total || 0;
      const start = total ? ((data.page - 1) * data.page_size) + 1 : 0;
      const end = Math.min(total, data.page * data.page_size);
      document.getElementById("knowledgeSummary").textContent = total
        ? ("Showing " + start + "-" + end + " of " + total + " notes")
        : (query ? "No matching knowledge." : "No knowledge entries yet.");
      if (!rows.length) list.innerHTML = "<p class='muted'>" + (query ? "No matching knowledge." : "No knowledge entries yet.") + "</p>";
      rows.forEach(item => {
        list.appendChild(renderKnowledge(item));
      });
      renderPager("knowledge", data);
    }
    function renderKnowledge(item, editing) {
      const wrap = editing
        ? card((item.topic || "general") + " · " + (item.updated_at || item.created_at || ""))
        : card((item.topic || "general") + " · " + (item.updated_at || item.created_at || ""), [
            actionLink("Edit", () => {
              wrap.replaceWith(renderKnowledge(item, true));
            }),
            actionLink("Delete", async () => {
              if (!(await askConfirm("Delete this knowledge note?"))) return;
              try {
                await api("/api/knowledge/" + item.id, { method: "DELETE" });
                setStatus("Knowledge deleted.");
                await loadAll();
              } catch (err) {
                setStatus(err.message);
              }
            })
          ]);
      if (editing) {
        const topicField = labeledField("Topic", item.topic || "", false);
        const titleField = labeledField("Title", item.title || "", false);
        const contentField = labeledField("Facts", item.content || "", true);
        const tagsField = labeledField("Tags", item.tags || "", false);
        wrap.appendChild(topicField.field);
        wrap.appendChild(titleField.field);
        wrap.appendChild(contentField.field);
        wrap.appendChild(tagsField.field);
        wrap.appendChild(actionRow([
          actionButton("Save", async () => {
            try {
              await api("/api/knowledge/" + item.id, {
                method: "POST",
                body: JSON.stringify({
                  topic: topicField.input.value.trim(),
                  title: titleField.input.value.trim(),
                  content: contentField.input.value.trim(),
                  tags: tagsField.input.value.trim()
                })
              });
              setStatus("Knowledge saved.");
              await loadAll();
            } catch (err) {
              setStatus(err.message);
            }
          }),
          actionButton("Cancel", () => {
            wrap.replaceWith(renderKnowledge(item, false));
          })
        ]));
        return wrap;
      }
      const title = document.createElement("div");
      title.className = "title";
      title.textContent = item.title || "";
      wrap.appendChild(title);
      wrap.appendChild(block("Facts", item.content || ""));
      if (item.tags) wrap.appendChild(block("Tags", item.tags));
      return wrap;
    }
    async function loadMemory() {
      const data = await api("/api/memory");
      document.getElementById("contextHours").value = data.context_hours;
      document.getElementById("contextRecent").value = data.context_recent;
    }
    function renderModelTools(tools) {
      const root = document.getElementById("modelTools");
      root.innerHTML = "";
      (tools || []).forEach((tool, index) => {
        const fn = tool.function || {};
        const card = document.createElement("div");
        card.className = "card";
        card.dataset.toolIndex = String(index);
        const head = document.createElement("div");
        head.className = "card-head";
        const heading = document.createElement("div");
        heading.className = "title";
        heading.textContent = fn.name || "Tool";
        const actions = document.createElement("div");
        actions.className = "actions";
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "record-action";
        remove.textContent = "Remove";
        remove.onclick = async () => {
          if (!(await askConfirm("Remove tool " + (fn.name || "") + "?", "Remove"))) return;
          try {
            await api("/api/tools/" + encodeURIComponent(fn.name || ""), { method: "DELETE" });
            await loadModel();
            setStatus("Tool removed.");
          } catch (err) {
            setStatus(err.message);
          }
        };
        actions.appendChild(remove);
        head.appendChild(heading);
        head.appendChild(actions);
        card.appendChild(head);
        const enableWrap = document.createElement("div");
        enableWrap.className = "check-row";
        const enable = document.createElement("input");
        enable.type = "checkbox";
        enable.className = "tool-enabled";
        enable.id = "toolEnabled" + index;
        enable.checked = tool.enabled !== false;
        const enableLabel = document.createElement("label");
        enableLabel.htmlFor = enable.id;
        enableLabel.textContent = "Enabled";
        enableWrap.appendChild(enable);
        enableWrap.appendChild(enableLabel);
        card.appendChild(enableWrap);
        const nameField = document.createElement("div");
        nameField.className = "field";
        const nameLabel = document.createElement("label");
        nameLabel.textContent = "Tool name";
        const nameInput = document.createElement("input");
        nameInput.className = "tool-name";
        nameInput.value = fn.name || "";
        nameInput.readOnly = true;
        nameField.appendChild(nameLabel);
        nameField.appendChild(nameInput);
        card.appendChild(nameField);
        const folderField = document.createElement("div");
        folderField.className = "field";
        const folderLabel = document.createElement("label");
        folderLabel.textContent = "Tool folder";
        const folderInput = document.createElement("input");
        folderInput.className = "tool-folder";
        folderInput.value = tool.folder || "";
        folderInput.readOnly = true;
        folderField.appendChild(folderLabel);
        folderField.appendChild(folderInput);
        card.appendChild(folderField);
        const descField = document.createElement("div");
        descField.className = "field";
        const descLabel = document.createElement("label");
        descLabel.textContent = "Description";
        const descInput = document.createElement("textarea");
        descInput.className = "tool-description";
        descInput.rows = 3;
        descInput.value = fn.description || "";
        descField.appendChild(descLabel);
        descField.appendChild(descInput);
        card.appendChild(descField);
        const paramField = document.createElement("div");
        paramField.className = "field";
        const paramLabel = document.createElement("label");
        paramLabel.textContent = "Parameters";
        const paramInput = document.createElement("textarea");
        paramInput.className = "tool-params";
        paramInput.rows = 6;
        paramInput.value = JSON.stringify(fn.parameters || {}, null, 2);
        paramField.appendChild(paramLabel);
        paramField.appendChild(paramInput);
        card.appendChild(paramField);
        root.appendChild(card);
      });
    }
    function collectModelTools() {
      return Array.from(document.querySelectorAll("#modelTools .card")).map(card => {
        let parameters = {};
        try {
          parameters = JSON.parse(card.querySelector(".tool-params").value || "{}");
        } catch (err) {
          throw new Error("Tool parameters must be valid JSON.");
        }
        return {
          type: "function",
          enabled: card.querySelector(".tool-enabled").checked,
          function: {
            name: card.querySelector(".tool-name").value.trim(),
            description: card.querySelector(".tool-description").value.trim(),
            parameters: parameters
          }
        };
      });
    }
    async function loadModel() {
      const data = await api("/api/model");
      document.getElementById("modelSystemPrompt").value = data.system_prompt || "";
      document.getElementById("modelReplyChars").value = data.reply_chars;
      document.getElementById("modelToolRounds").value = data.max_tool_rounds;
      document.getElementById("modelCommandTimeout").value = data.command_timeout_sec;
      document.getElementById("modelReplyBudget").value = data.reply_budget_sec;
      document.getElementById("modelTemperature").value = data.temperature;
      document.getElementById("modelMaxTokens").value = data.max_tokens;
      document.getElementById("modelContextChars").value = data.context_chars;
      document.getElementById("modelId").value = data.model_id || "";
      document.getElementById("modelAliases").value = (data.aliases || []).join(", ");
      document.getElementById("modelPath").value = data.model_path || "";
      document.getElementById("modelDtype").value = data.dtype || "";
      document.getElementById("modelContextSize").value = data.context_size;
      document.getElementById("gatewayTemperature").value = data.gateway_temperature;
      document.getElementById("gatewayMaxTokens").value = data.gateway_max_tokens;
      document.getElementById("modelThinking").checked = Boolean(data.enable_thinking);
      renderModelTools(data.tools || []);
    }
    async function loadSettings() {
      const data = await api("/api/settings");
      document.getElementById("retentionDays").value = data.retention_days;
      document.getElementById("maxSizeMb").value = data.max_size_mb;
      const usage = data.usage || {};
      document.getElementById("usageText").textContent =
        "Current logs: " + (usage.conversation_count || 0) +
        " conversations, " + formatBytes(usage.log_bytes || 0) +
        " of conversation text, database " + formatBytes(usage.db_bytes || 0) + ".";
      const account = await api("/api/account");
      document.getElementById("accountUsername").value = account.username || "";
      document.getElementById("accountEmail").value = account.email || "";
    }
    async function loadAll() {
      try {
        setStatus("Loading...");
        await loadConversations();
        await loadKnowledge();
        await loadSettings();
        await loadMemory();
        await loadModel();
        await loadSmtp();
        await loadSecrets();
        await loadRuntime();
        setStatus("");
      } catch (err) {
        setStatus(err.message);
      }
    }
    document.getElementById("setupBtn").onclick = async () => {
      try {
        const data = await api("/api/setup", {
          method: "POST",
          body: JSON.stringify({
            username: document.getElementById("setupUsername").value.trim(),
            password: document.getElementById("setupPassword").value
          })
        });
        sessionToken = data.token || "";
        clearSecrets();
        showView("app");
        showTab("conversations");
        await loadAll();
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("loginBtn").onclick = async () => {
      try {
        const data = await api("/api/login", {
          method: "POST",
          body: JSON.stringify({
            username: document.getElementById("loginUsername").value.trim(),
            password: document.getElementById("loginPassword").value
          })
        });
        sessionToken = data.token || "";
        clearSecrets();
        showView("app");
        showTab("conversations");
        await loadAll();
      } catch (err) {
        setStatus(err.message);
      }
    };
    ["loginUsername", "loginPassword"].forEach(id => {
      document.getElementById(id).addEventListener("keydown", event => {
        if (event.key === "Enter") {
          event.preventDefault();
          document.getElementById("loginBtn").click();
        }
      });
    });
    async function loadForgotState() {
      const data = await api("/api/forgot");
      const ready = Boolean(data.enabled);
      document.getElementById("sendCodeBtn").disabled = !ready;
      document.getElementById("forgotHint").textContent = ready
        ? ""
        : "Send code is disabled until a recovery email and SMTP server are saved in Settings.";
    }
    document.getElementById("forgotLink").onclick = async () => {
      setStatus("");
      showView("forgot");
      try {
        await loadForgotState();
      } catch (err) {
        document.getElementById("sendCodeBtn").disabled = true;
        setStatus(err.message);
      }
    };
    document.getElementById("importToolBtn").onclick = async () => {
      const input = document.getElementById("importToolZip");
      const file = input.files && input.files[0];
      if (!file) {
        setStatus("Select a .zip file.");
        return;
      }
      if (!String(file.name || "").toLowerCase().endsWith(".zip")) {
        setStatus("Select a .zip file.");
        return;
      }
      try {
        const form = new FormData();
        form.append("file", file, file.name);
        await apiUpload("/api/tools/import", form);
        input.value = "";
        await loadModel();
        setStatus("Tool zip imported.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveModelBtn").onclick = async () => {
      try {
        const data = await api("/api/model", {
          method: "POST",
          body: JSON.stringify({
            system_prompt: document.getElementById("modelSystemPrompt").value,
            tools: collectModelTools(),
            reply_chars: Number(document.getElementById("modelReplyChars").value),
            max_tool_rounds: Number(document.getElementById("modelToolRounds").value),
            command_timeout_sec: Number(document.getElementById("modelCommandTimeout").value),
            reply_budget_sec: Number(document.getElementById("modelReplyBudget").value),
            temperature: Number(document.getElementById("modelTemperature").value),
            max_tokens: Number(document.getElementById("modelMaxTokens").value),
            context_chars: Number(document.getElementById("modelContextChars").value),
            model_id: document.getElementById("modelId").value.trim(),
            aliases: document.getElementById("modelAliases").value,
            model_path: document.getElementById("modelPath").value.trim(),
            dtype: document.getElementById("modelDtype").value.trim(),
            context_size: Number(document.getElementById("modelContextSize").value),
            gateway_temperature: Number(document.getElementById("gatewayTemperature").value),
            gateway_max_tokens: Number(document.getElementById("gatewayMaxTokens").value),
            enable_thinking: document.getElementById("modelThinking").checked
          })
        });
        await loadModel();
        setStatus(data.restart_required
          ? "Model settings saved. Restart the LLM gateway for gateway model changes."
          : "Model settings saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveMemoryBtn").onclick = async () => {
      try {
        await api("/api/memory", {
          method: "POST",
          body: JSON.stringify({
            context_hours: Number(document.getElementById("contextHours").value),
            context_recent: Number(document.getElementById("contextRecent").value)
          })
        });
        await loadMemory();
        setStatus("AI log reading settings saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveRuntimeBtn").onclick = async () => {
      try {
        const data = await api("/api/runtime", {
          method: "POST",
          body: JSON.stringify({
            host: document.getElementById("cfgHost").value.trim(),
            port: Number(document.getElementById("cfgPort").value),
            db_path: document.getElementById("cfgDbPath").value.trim(),
            smtp_secret_path: document.getElementById("cfgSmtpSecretPath").value.trim(),
            api_secret_path: document.getElementById("cfgApiSecretPath").value.trim(),
            gateway_secret_path: document.getElementById("cfgGatewaySecretPath").value.trim(),
            smtp_import_path: document.getElementById("cfgSmtpImportPath").value.trim(),
            session_ttl_sec: Number(document.getElementById("cfgSessionTtl").value),
            reset_ttl_sec: Number(document.getElementById("cfgResetTtl").value),
            reset_code_length: Number(document.getElementById("cfgResetCodeLength").value),
            reset_max_attempts: Number(document.getElementById("cfgResetMaxAttempts").value),
            login_limit: Number(document.getElementById("cfgLoginLimit").value),
            login_window_sec: Number(document.getElementById("cfgLoginWindow").value),
            forgot_limit: Number(document.getElementById("cfgForgotLimit").value),
            forgot_window_sec: Number(document.getElementById("cfgForgotWindow").value),
            reset_limit: Number(document.getElementById("cfgResetLimit").value),
            reset_window_sec: Number(document.getElementById("cfgResetWindow").value),
            max_body_bytes: Number(document.getElementById("cfgMaxBody").value),
            max_text: Number(document.getElementById("cfgMaxText").value)
          })
        });
        await loadRuntime();
        setStatus(data.restart_required ? "Paths and constants saved. Restart the website for host, port, or database path changes." : "Paths and constants saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveSecretsBtn").onclick = async () => {
      try {
        await api("/api/secrets", {
          method: "POST",
          body: JSON.stringify({
            gateway_api_key: document.getElementById("gatewayApiKey").value,
            logging_api_secret: document.getElementById("loggingApiSecret").value
          })
        });
        await loadSecrets();
        setStatus("API keys saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveSmtpBtn").onclick = async () => {
      try {
        await api("/api/smtp", {
          method: "POST",
          body: JSON.stringify({
            host: document.getElementById("smtpHost").value.trim(),
            port: Number(document.getElementById("smtpPort").value),
            smtp_username: document.getElementById("smtpUser").value.trim(),
            password: document.getElementById("smtpPassword").value,
            from_addr: document.getElementById("smtpFrom").value.trim(),
            use_ssl: document.getElementById("smtpSsl").checked
          })
        });
        document.getElementById("smtpPassword").value = "";
        setStatus("SMTP settings saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("backLoginBtn").onclick = () => { setStatus(""); showView("login"); };
    document.getElementById("sendCodeBtn").onclick = async () => {
      try {
        await api("/api/forgot", {
          method: "POST",
          body: JSON.stringify({})
        });
        setStatus("A 5 letter code was sent to the recovery email in Settings.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("resetBtn").onclick = async () => {
      try {
        await api("/api/reset", {
          method: "POST",
          body: JSON.stringify({
            code: document.getElementById("resetCode").value.trim(),
            password: document.getElementById("resetPassword").value
          })
        });
        clearSecrets();
        document.getElementById("resetCode").value = "";
        showView("login");
        setStatus("Password reset. Please login.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("logoutBtn").onclick = async () => {
      try { await api("/api/logout", { method: "POST", body: "{}" }); } catch (err) {}
      sessionToken = "";
      clearSecrets();
      showView("login");
      setStatus("");
    };
    function showTab(tab) {
      document.querySelectorAll(".tabs button").forEach(item => {
        item.classList.toggle("active", item.dataset.tab === tab);
      });
      document.getElementById("chatTab").hidden = tab !== "chat";
      document.getElementById("conversationsTab").hidden = tab !== "conversations";
      document.getElementById("knowledgeTab").hidden = tab !== "knowledge";
      document.getElementById("modelTab").hidden = tab !== "model";
      document.getElementById("settingsTab").hidden = tab !== "settings";
      if (tab === "conversations") loadConversations().catch(err => setStatus(err.message));
    }
    document.querySelectorAll(".tabs button").forEach(button => {
      button.onclick = () => {
        showTab(button.dataset.tab);
      };
    });
    function appendChatMessage(role, text) {
      const root = document.getElementById("chatMessages");
      if (root.querySelector(".muted") && !root.querySelector(".chat-msg")) root.innerHTML = "";
      const wrap = document.createElement("div");
      wrap.className = "chat-msg";
      const who = document.createElement("div");
      who.className = "who";
      who.textContent = role;
      const body = document.createElement("p");
      body.className = "text";
      fillLinkedText(body, text || "", collectPathBases([text || ""]));
      wrap.appendChild(who);
      wrap.appendChild(body);
      root.appendChild(wrap);
      root.scrollTop = root.scrollHeight;
    }
    async function sendChatMessage() {
      const input = document.getElementById("chatInput");
      const button = document.getElementById("chatSendBtn");
      const text = input.value.trim();
      if (!text) {
        setStatus("Enter a message.");
        return;
      }
      appendChatMessage("You", text);
      input.value = "";
      button.disabled = true;
      try {
        setStatus("Waiting for the local AI...");
        const data = await api("/api/chat", {
          method: "POST",
          body: JSON.stringify({ message: text })
        });
        appendChatMessage("AI", data.reply || "");
        setStatus("");
      } catch (err) {
        appendChatMessage("AI", err.message);
        setStatus(err.message);
      } finally {
        button.disabled = false;
        input.focus();
      }
    }
    document.getElementById("chatSendBtn").onclick = () => {
      sendChatMessage();
    };
    document.getElementById("chatInput").addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        sendChatMessage();
      }
    });
    async function runConversationSearch() {
      state.conversations.page = 1;
      try {
        setStatus(document.getElementById("query").value.trim() ? "Searching with the local AI..." : "Loading...");
        await loadConversations();
        setStatus("");
      } catch (err) {
        setStatus(err.message);
      }
    }
    document.getElementById("searchBtn").onclick = () => {
      runConversationSearch();
    };
    document.getElementById("query").addEventListener("keydown", event => {
      if (event.key === "Enter") {
        runConversationSearch();
      }
    });
    document.getElementById("addKnowledge").onclick = async () => {
      try {
        await api("/api/knowledge", {
          method: "POST",
          body: JSON.stringify({
            topic: document.getElementById("topic").value.trim(),
            title: document.getElementById("title").value.trim(),
            content: document.getElementById("content").value.trim(),
            tags: document.getElementById("tags").value.trim()
          })
        });
        document.getElementById("topic").value = "";
        document.getElementById("title").value = "";
        document.getElementById("content").value = "";
        document.getElementById("tags").value = "";
        state.knowledge.page = 1;
        await loadAll();
        setStatus("Knowledge saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveSettings").onclick = async () => {
      try {
        const data = await api("/api/settings", {
          method: "POST",
          body: JSON.stringify({
            retention_days: Number(document.getElementById("retentionDays").value),
            max_size_mb: Number(document.getElementById("maxSizeMb").value)
          })
        });
        await loadAll();
        const deleted = data.deleted || {};
        setStatus("Settings saved. Deleted " + (deleted.total || 0) + " logs.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveUsername").onclick = async () => {
      try {
        const data = await api("/api/account", {
          method: "POST",
          body: JSON.stringify({ username: document.getElementById("accountUsername").value.trim() })
        });
        document.getElementById("accountUsername").value = data.username || "";
        setStatus("Username saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("saveEmail").onclick = async () => {
      try {
        await api("/api/account", {
          method: "POST",
          body: JSON.stringify({ email: document.getElementById("accountEmail").value.trim() })
        });
        setStatus("Recovery email saved.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    document.getElementById("changePassword").onclick = async () => {
      try {
        await api("/api/password", {
          method: "POST",
          body: JSON.stringify({
            current_password: document.getElementById("currentPassword").value,
            new_password: document.getElementById("newPassword").value
          })
        });
        clearSecrets();
        setStatus("Password updated.");
      } catch (err) {
        setStatus(err.message);
      }
    };
    maskSecrets();
    clearSecrets();
    loadSetupState();
  </script>
</body>
</html>
"""


def resolve_path(value, base):
    text = str(value or "").strip()
    if not text:
        return Path()
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = Path(base) / path
    return path.resolve()


def display_path(path, base):
    path = Path(path)
    try:
        return str(path.resolve().relative_to(Path(base).resolve()))
    except ValueError:
        return str(path)


def as_int(value, default, minimum=None, maximum=None):
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = int(default)
    if minimum is not None:
        number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def load_settings(path):
    path = Path(path).expanduser().resolve()
    data = yaml.safe_load(path.read_text()) or {}
    server = data.get("server") or {}
    logging_server = data.get("logging_server") or {}
    base = path.parent
    settings = {
        "config_path": path,
        "base_dir": base,
        "host": str(logging_server.get("host") or "0.0.0.0"),
        "port": as_int(logging_server.get("port"), 8010, 1, 65535),
        "db_path": resolve_path(logging_server.get("db_path") or "data/glasses_memory.db", base),
        "smtp_secret_path": resolve_path(logging_server.get("smtp_secret_path") or "data/smtp.secret", base),
        "api_secret_path": resolve_path(logging_server.get("api_secret_path") or "data/log_api.secret", base),
        "gateway_secret_path": resolve_path(logging_server.get("gateway_secret_path") or server.get("gateway_secret_path") or "data/gateway.secret", base),
        "smtp_import_path": resolve_path(logging_server.get("smtp_import_path") or "", base) if str(logging_server.get("smtp_import_path") or "").strip() else Path(),
        "retention_days": float(logging_server.get("retention_days") or 0),
        "max_size_mb": float(logging_server.get("max_size_mb") or 0),
        "username": str(logging_server.get("username") or "root"),
        "session_ttl_sec": as_int(logging_server.get("session_ttl_sec"), 43200, 60),
        "reset_ttl_sec": as_int(logging_server.get("reset_ttl_sec"), 900, 60),
        "reset_code_length": as_int(logging_server.get("reset_code_length"), 5, 4, 12),
        "reset_max_attempts": as_int(logging_server.get("reset_max_attempts"), 5, 1),
        "login_limit": as_int(logging_server.get("login_limit"), 8, 1),
        "login_window_sec": as_int(logging_server.get("login_window_sec"), 900, 1),
        "forgot_limit": as_int(logging_server.get("forgot_limit"), 3, 1),
        "forgot_window_sec": as_int(logging_server.get("forgot_window_sec"), 3600, 1),
        "reset_limit": as_int(logging_server.get("reset_limit"), 8, 1),
        "reset_window_sec": as_int(logging_server.get("reset_window_sec"), 900, 1),
        "max_body_bytes": as_int(logging_server.get("max_body_bytes"), 262144, 1024),
        "max_text": as_int(logging_server.get("max_text"), 20000, 100),
        "context_hours": as_int(logging_server.get("context_hours"), 0, 0, 8760),
        "context_recent": as_int(logging_server.get("context_recent"), 8, 1, 50),
        "context_chars": as_int(logging_server.get("context_chars"), 12000, 500, 20000),
        "gateway_url": "http://127.0.0.1:%s" % as_int(server.get("port"), 8000, 1, 65535),
        "gateway_model": str((data.get("models") or {}).get("id") or "qwen"),
        "smtp": logging_server.get("smtp") or {},
        "seed_username": str(logging_server.get("username") or "root"),
    }
    settings["api_key"] = load_log_api_key(
        settings["api_secret_path"],
        str(logging_server.get("api_key") or server.get("api_key") or ""),
    )
    return settings


def parse_page(query):
    try:
        page = int((query.get("page") or ["1"])[0])
    except ValueError:
        page = 1
    try:
        page_size = int((query.get("page_size") or ["10"])[0])
    except ValueError:
        page_size = 10
    page = max(1, page)
    page_size = min(100, max(1, page_size))
    return page, page_size, (query.get("q") or [""])[0]


IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}
TEXT_SUFFIXES = {
    ".txt", ".md", ".py", ".json", ".yaml", ".yml", ".log", ".csv", ".html",
    ".css", ".js", ".xml", ".ini", ".cfg", ".toml", ".sh",
}
DENIED_FILE_NAMES = {
    "id_rsa", "id_ed25519", "id_ecdsa", "authorized_keys", "known_hosts",
}
DENIED_SUFFIXES = {".secret", ".db", ".sqlite", ".sqlite3", ".pem", ".key"}
DENIED_PREFIXES = ("/proc", "/sys", "/dev", "/run", "/boot")
MAX_VIEW_TEXT_BYTES = 512 * 1024
MAX_VIEW_IMAGE_BYTES = 16 * 1024 * 1024
ABS_PATH_RE = re.compile(r"(?<![:/\w])(/[^\s`'\"]+)")


def clean_view_path(value):
    text = str(value or "").strip().strip("`\"'")
    if not text or "\x00" in text or len(text) > 1000:
        raise ValueError("invalid path")
    return text


def image_content_type(path, data):
    suffix = path.suffix.lower()
    expected = IMAGE_TYPES.get(suffix)
    if not expected:
        return ""
    if suffix == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
        return expected
    if suffix in (".jpg", ".jpeg") and data.startswith(b"\xff\xd8"):
        return expected
    if suffix == ".gif" and data.startswith((b"GIF87a", b"GIF89a")):
        return expected
    if suffix == ".webp" and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return expected
    if suffix == ".bmp" and data.startswith(b"BM"):
        return expected
    return ""


def path_is_denied(path, store):
    resolved = str(path)
    if any(resolved == prefix or resolved.startswith(prefix + "/") for prefix in DENIED_PREFIXES):
        return True
    if any(part == ".ssh" for part in path.parts):
        return True
    name = path.name.lower()
    if name in DENIED_FILE_NAMES or path.suffix.lower() in DENIED_SUFFIXES:
        return True
    runtime = store.runtime or {}
    blocked = [
        store.db_path,
        runtime.get("db_path"),
        runtime.get("smtp_secret_path"),
        runtime.get("api_secret_path"),
        runtime.get("gateway_secret_path"),
    ]
    for item in blocked:
        if not item:
            continue
        try:
            if path == Path(item).expanduser().resolve():
                return True
        except OSError:
            continue
    return False


def knowledge_dir_bases(store):
    bases = []
    try:
        rows = store.list_knowledge(page=1, page_size=100)["knowledge"]
    except Exception:
        rows = []
    for row in rows:
        blob = " ".join(
            str(row.get(key) or "") for key in ("topic", "title", "content", "tags")
        )
        for match in ABS_PATH_RE.findall(blob):
            candidate = Path(match.rstrip(".,;:!?)。，、")).expanduser()
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if resolved.is_dir():
                bases.append(str(resolved))
            elif resolved.parent.is_dir():
                bases.append(str(resolved.parent))
    bases.append(str(ROOT))
    return bases


SSH_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")
SSH_USER_RE = re.compile(r"^[A-Za-z0-9._-]+$")
REMOTE_VIEW_PY = r"""
import base64, json, os, stat, sys

DENIED_PREFIXES = ("/proc", "/sys", "/dev", "/run", "/boot")
DENIED_NAMES = {"id_rsa", "id_ed25519", "id_ecdsa", "authorized_keys", "known_hosts"}
DENIED_SUFFIXES = {".secret", ".db", ".sqlite", ".sqlite3", ".pem", ".key"}
IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}
TEXT_SUFFIXES = {
    ".txt", ".md", ".py", ".json", ".yaml", ".yml", ".log", ".csv", ".html",
    ".css", ".js", ".xml", ".ini", ".cfg", ".toml", ".sh",
}
MAX_TEXT = 512 * 1024
MAX_IMAGE = 16 * 1024 * 1024


def denied(path):
    if any(path == prefix or path.startswith(prefix + "/") for prefix in DENIED_PREFIXES):
        return True
    parts = [part for part in path.split("/") if part]
    if ".ssh" in parts:
        return True
    name = os.path.basename(path).lower()
    _, ext = os.path.splitext(name)
    return name in DENIED_NAMES or ext in DENIED_SUFFIXES


def fail(message):
    print(json.dumps({"ok": False, "error": message}))
    raise SystemExit(0)


path = os.path.normpath(sys.argv[1] if len(sys.argv) > 1 else "/")
if not path.startswith("/"):
    fail("invalid path")
if denied(path):
    fail("this file cannot be viewed")
try:
    if os.path.islink(path):
        path = os.path.realpath(path)
        if denied(path):
            fail("this file cannot be viewed")
    info = os.stat(path)
except FileNotFoundError:
    fail("file not found")
except OSError:
    fail("this file cannot be viewed")

if stat.S_ISDIR(info.st_mode):
    entries = []
    truncated = False
    try:
        names = os.listdir(path)
    except OSError:
        fail("this file cannot be viewed")
    items = []
    for name in names:
        child = os.path.join(path, name)
        try:
            real = os.path.realpath(child)
            if denied(real):
                continue
            kind = "dir" if os.path.isdir(real) else "file" if os.path.isfile(real) else ""
        except OSError:
            continue
        if kind:
            items.append((kind != "dir", name.lower(), name, kind))
    items.sort()
    for _, _, name, kind in items:
        entries.append({"name": name, "kind": kind})
        if len(entries) >= 200:
            truncated = True
            break
    print(json.dumps({"ok": True, "kind": "folder", "path": path, "entries": entries, "truncated": truncated}))
    raise SystemExit(0)

if not stat.S_ISREG(info.st_mode):
    fail("this file type cannot be viewed")

suffix = os.path.splitext(path)[1].lower()
size = info.st_size
if suffix in IMAGE_TYPES:
    if size > MAX_IMAGE:
        fail("image is too large to view")
    try:
        data = open(path, "rb").read()
    except OSError:
        fail("this file cannot be viewed")
    print(json.dumps({
        "ok": True,
        "kind": "image",
        "path": path,
        "content_type": IMAGE_TYPES[suffix],
        "data": base64.b64encode(data).decode("ascii"),
    }))
    raise SystemExit(0)

if size > MAX_TEXT:
    fail("text file is too large to view")
try:
    data = open(path, "rb").read()
except OSError:
    fail("this file cannot be viewed")
if b"\x00" in data:
    fail("this file type cannot be viewed")
try:
    text = data.decode("utf-8")
except UnicodeDecodeError:
    if suffix in TEXT_SUFFIXES:
        text = data.decode("utf-8", "replace")
    else:
        fail("this file type cannot be viewed")
if len(text) > 200000:
    text = text[:200000] + "\n\n[truncated]"
print(json.dumps({"ok": True, "kind": "text", "path": path, "text": text}))
"""
REMOTE_VIEW_SH = r"""
path=$1
case "$path" in
  /proc|/proc/*|/sys|/sys/*|/dev|/dev/*|/run|/run/*|/boot|/boot/*)
    echo "ERR this file cannot be viewed"
    exit 0
    ;;
esac
case "$path" in
  */.ssh|*/.ssh/*)
    echo "ERR this file cannot be viewed"
    exit 0
    ;;
esac
name=${path##*/}
lower=$(printf '%s' "$name" | tr 'A-Z' 'a-z')
case "$lower" in
  id_rsa|id_ed25519|id_ecdsa|authorized_keys|known_hosts|*.secret|*.db|*.sqlite|*.sqlite3|*.pem|*.key)
    echo "ERR this file cannot be viewed"
    exit 0
    ;;
esac
if [ ! -e "$path" ] && [ ! -L "$path" ]; then
  echo "ERR file not found"
  exit 0
fi
if [ -d "$path" ]; then
  echo "KIND folder"
  echo "PATH $path"
  count=0
  truncated=0
    ls -1A "$path" 2>/dev/null | LC_ALL=C sort -f | while IFS= read -r entry; do
    [ -n "$entry" ] || continue
    child=$path/$entry
    [ "$path" = "/" ] && child=/$entry
    if [ "$path" = "/" ]; then
      case "$entry" in
        proc|sys|dev|run|boot) continue ;;
      esac
    fi
    case "$entry" in
      .ssh) continue ;;
    esac
    elower=$(printf '%s' "$entry" | tr 'A-Z' 'a-z')
    case "$elower" in
      id_rsa|id_ed25519|id_ecdsa|authorized_keys|known_hosts|*.secret|*.db|*.sqlite|*.sqlite3|*.pem|*.key) continue ;;
    esac
    if [ -d "$child" ]; then
      kind=dir
    elif [ -f "$child" ]; then
      kind=file
    else
      continue
    fi
    printf 'ENTRY\t%s\t%s\n' "$kind" "$entry"
  done
  exit 0
fi
if [ ! -f "$path" ]; then
  echo "ERR this file type cannot be viewed"
  exit 0
fi
size=$(wc -c < "$path" 2>/dev/null | tr -d ' ')
echo "KIND file"
echo "PATH $path"
echo "SIZE ${size:-0}"
echo "DATA"
base64 "$path" 2>/dev/null
"""


def clean_ssh_host(value):
    text = str(value or "").strip()
    if text.lower().startswith("ssh "):
        text = text[4:].strip()
    if "@" in text:
        text = text.rsplit("@", 1)[-1].strip()
    if not text or len(text) > 253 or not SSH_HOST_RE.match(text):
        raise ValueError("invalid host")
    return text


def clean_ssh_user(value):
    text = str(value or "").strip()
    if not text or len(text) > 64 or not SSH_USER_RE.match(text):
        raise ValueError("invalid username")
    return text


def clean_ssh_port(value):
    try:
        port = int(value or 22)
    except (TypeError, ValueError):
        raise ValueError("invalid port")
    if port < 1 or port > 65535:
        raise ValueError("invalid port")
    return port


def clean_remote_path(value):
    text = str(value or "").strip().strip("`\"'")
    if not text or "\x00" in text or "\n" in text or "\r" in text or len(text) > 1000:
        raise ValueError("invalid path")
    if not text.startswith("/"):
        text = "/" + text
    path = posixpath.normpath(text)
    if not path.startswith("/"):
        raise ValueError("invalid path")
    return path


def ssh_run(item, remote_command, stdin_text=None, timeout=20):
    askpass = tempfile.NamedTemporaryFile("w", delete=False, prefix="ssh-askpass-")
    try:
        askpass.write("#!/bin/sh\nprintf '%s\\n' \"$SSH_LOGIN_PASSWORD\"\n")
        askpass.close()
        os.chmod(askpass.name, 0o700)
        env = os.environ.copy()
        env["SSH_ASKPASS"] = askpass.name
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env["DISPLAY"] = env.get("DISPLAY") or "none"
        env["SSH_LOGIN_PASSWORD"] = item["password"]
        completed = subprocess.run(
            [
                "ssh",
                "-o",
                "StrictHostKeyChecking=accept-new",
                "-o",
                "PreferredAuthentications=password",
                "-o",
                "PubkeyAuthentication=no",
                "-o",
                "NumberOfPasswordPrompts=1",
                "-o",
                "ConnectTimeout=8",
                "-p",
                str(item.get("port") or 22),
                "%s@%s" % (item["username"], item["host"]),
                remote_command,
            ],
            input=stdin_text,
            text=True,
            capture_output=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("ssh timed out")
    except OSError:
        raise ValueError("could not start ssh")
    finally:
        try:
            os.unlink(askpass.name)
        except OSError:
            pass
    if completed.returncode != 0:
        err = (completed.stderr or completed.stdout or "").strip().lower()
        if "permission denied" in err or "authentication" in err:
            raise ValueError("ssh login failed")
        if "could not resolve" in err or "name or service not known" in err:
            raise ValueError("host not found")
        if "timed out" in err or "connection timed out" in err:
            raise ValueError("ssh timed out")
        if "python3" in err and ("not found" in err or "no such file" in err):
            raise ValueError("remote python3 is missing")
        raise ValueError("could not connect")
    return completed.stdout or ""


def resolve_ssh_login(payload):
    host = clean_ssh_host(payload.get("host"))
    port = clean_ssh_port(payload.get("port"))
    username = clean_ssh_user(payload.get("username"))
    password = str(payload.get("password") or "")
    if not password or len(password) > 200:
        raise ValueError("enter the ssh password")
    return {"username": username, "host": host, "port": port, "password": password}


def connect_ssh_server(payload):
    item = resolve_ssh_login(payload)
    output = ssh_run(item, "echo ok", timeout=15)
    if "ok" not in output:
        raise ValueError("could not connect")
    return item


def remote_denied_name(name):
    lower = str(name or "").lower()
    suffix = Path(lower).suffix
    return lower in DENIED_FILE_NAMES or suffix in DENIED_SUFFIXES or lower == ".ssh"


def parse_remote_shell_view(output, path):
    lines = str(output or "").splitlines()
    if not lines:
        raise ValueError("could not read remote file")
    if lines[0].startswith("ERR "):
        raise ValueError(lines[0][4:] or "could not read remote file")
    info = {}
    entries = []
    data_lines = []
    in_data = False
    for line in lines:
        if in_data:
            data_lines.append(line)
            continue
        if line == "DATA":
            in_data = True
            continue
        if line.startswith("ENTRY\t"):
            parts = line.split("\t", 2)
            if len(parts) == 3 and not remote_denied_name(parts[2]):
                entries.append({"name": parts[2], "kind": parts[1]})
            continue
        if " " in line:
            key, value = line.split(" ", 1)
            info[key] = value
    kind = info.get("KIND")
    resolved = info.get("PATH") or path
    if kind == "folder":
        truncated = len(entries) > 200
        entries = sorted(entries, key=lambda item: (item.get("kind") != "dir", str(item.get("name") or "").lower()))
        return {
            "kind": "folder",
            "path": resolved,
            "entries": entries[:200],
            "truncated": truncated,
        }
    if kind != "file":
        raise ValueError("could not read remote file")
    try:
        size = int(info.get("SIZE") or 0)
    except ValueError:
        size = 0
    suffix = Path(resolved).suffix.lower()
    if suffix in IMAGE_TYPES and size > MAX_VIEW_IMAGE_BYTES:
        raise ValueError("image is too large to view")
    if suffix not in IMAGE_TYPES and size > MAX_VIEW_TEXT_BYTES:
        raise ValueError("text file is too large to view")
    try:
        raw = base64.b64decode("".join(data_lines), validate=False)
    except Exception:
        raise ValueError("this file cannot be viewed")
    if suffix in IMAGE_TYPES:
        if len(raw) > MAX_VIEW_IMAGE_BYTES:
            raise ValueError("image is too large to view")
        content_type = image_content_type(Path(resolved), raw)
        if not content_type:
            raise ValueError("this file type cannot be viewed")
        return {
            "kind": "image",
            "path": resolved,
            "content_type": content_type,
            "data": raw,
        }
    if b"\x00" in raw:
        raise ValueError("this file type cannot be viewed")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        if suffix in TEXT_SUFFIXES:
            text = raw.decode("utf-8", errors="replace")
        else:
            raise ValueError("this file type cannot be viewed")
    if len(text) > 200000:
        text = text[:200000] + "\n\n[truncated]"
    return {"kind": "text", "path": resolved, "text": text}


def view_remote_file_python(item, path):
    output = ssh_run(
        item,
        "python3 - %s" % shlex.quote(path),
        stdin_text=REMOTE_VIEW_PY,
        timeout=30,
    )
    try:
        data = json.loads(output)
    except json.JSONDecodeError:
        raise ValueError("could not read remote file")
    if not data.get("ok"):
        raise ValueError(str(data.get("error") or "could not read remote file"))
    kind = data.get("kind")
    resolved = str(data.get("path") or path)
    if kind == "folder":
        return {
            "kind": "folder",
            "path": resolved,
            "entries": data.get("entries") or [],
            "truncated": bool(data.get("truncated")),
        }
    if kind == "image":
        try:
            raw = base64.b64decode(data.get("data") or "", validate=True)
        except Exception:
            raise ValueError("this file cannot be viewed")
        if len(raw) > MAX_VIEW_IMAGE_BYTES:
            raise ValueError("image is too large to view")
        content_type = image_content_type(Path(resolved), raw)
        if not content_type:
            raise ValueError("this file type cannot be viewed")
        return {
            "kind": "image",
            "path": resolved,
            "content_type": content_type,
            "data": raw,
        }
    if kind == "text":
        text = str(data.get("text") or "")
        if len(text) > 200000:
            text = text[:200000] + "\n\n[truncated]"
        return {"kind": "text", "path": resolved, "text": text}
    raise ValueError("this file type cannot be viewed")


def view_remote_file(item, raw_path):
    path = clean_remote_path(raw_path)
    try:
        return view_remote_file_python(item, path)
    except ValueError as exc:
        if str(exc) != "remote python3 is missing":
            raise
    output = ssh_run(
        item,
        "sh -s -- %s" % shlex.quote(path),
        stdin_text=REMOTE_VIEW_SH,
        timeout=30,
    )
    return parse_remote_shell_view(output, path)


class SshSessionStore:
    def __init__(self):
        self.lock = threading.Lock()
        self.sessions = {}

    def create(self, website_token, item):
        ssh_id = secrets.token_urlsafe(24)
        with self.lock:
            self.sessions[ssh_id] = {
                "website_token": website_token,
                "username": item["username"],
                "host": item["host"],
                "port": item["port"],
                "password": item["password"],
                "expires": time.time() + 3600,
            }
        return ssh_id

    def get(self, ssh_id, website_token):
        if not ssh_id or not website_token:
            return None
        with self.lock:
            item = self.sessions.get(ssh_id)
            if not item:
                return None
            if item["expires"] < time.time() or item["website_token"] != website_token:
                self.sessions.pop(ssh_id, None)
                return None
            return {
                "username": item["username"],
                "host": item["host"],
                "port": item["port"],
                "password": item["password"],
            }

    def drop(self, ssh_id, website_token):
        with self.lock:
            item = self.sessions.get(ssh_id)
            if item and item["website_token"] == website_token:
                self.sessions.pop(ssh_id, None)

    def drop_website(self, website_token):
        with self.lock:
            stale = [key for key, item in self.sessions.items() if item["website_token"] == website_token]
            for key in stale:
                self.sessions.pop(key, None)


class Store:
    def __init__(self, db_path, defaults=None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.defaults = defaults or {}
        self.runtime = self.defaults
        self.ai_search_cache = {"query": "", "ids": []}
        self._init()
        self.enforce_retention()

    def connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self):
        with self.lock, self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    source TEXT NOT NULL,
                    user_text TEXT NOT NULL,
                    assistant_text TEXT NOT NULL,
                    tools TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS knowledge (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS conversations_fts USING fts5(
                    user_text, assistant_text, tools, summary, content='conversations', content_rowid='id'
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                    topic, title, content, tags, content='knowledge', content_rowid='id'
                );
                """
            )
            existing = {
                row["key"]: row["value"]
                for row in conn.execute("SELECT key, value FROM settings").fetchall()
            }
            if "retention_days" not in existing:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)",
                    ("retention_days", str(self.defaults.get("retention_days", 0))),
                )
            if "max_size_mb" not in existing:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?)",
                    ("max_size_mb", str(self.defaults.get("max_size_mb", 0))),
                )
            self.ensure_auth_tables(conn)

    def _setting(self, conn, key, default="0"):
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def get_settings(self):
        with self.lock, self.connect() as conn:
            retention_days = float(self._setting(conn, "retention_days", "0") or 0)
            max_size_mb = float(self._setting(conn, "max_size_mb", "0") or 0)
        return {
            "retention_days": retention_days,
            "max_size_mb": max_size_mb,
            "usage": self.usage(),
        }

    def save_settings(self, payload):
        try:
            retention_days = float(payload.get("retention_days"))
            max_size_mb = float(payload.get("max_size_mb"))
        except (TypeError, ValueError):
            raise ValueError("retention_days and max_size_mb must be numbers")
        if retention_days < 0 or max_size_mb < 0:
            raise ValueError("retention_days and max_size_mb cannot be negative")
        with self.lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("retention_days", str(retention_days)),
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("max_size_mb", str(max_size_mb)),
            )
        deleted = self.enforce_retention()
        result = self.get_settings()
        result["deleted"] = deleted
        return result

    def overlay_runtime(self, settings):
        with self.lock, self.connect() as conn:
            rows = {
                item["key"]: item["value"]
                for item in conn.execute("SELECT key, value FROM settings").fetchall()
            }
        base = settings.get("base_dir") or ROOT
        for key in RUNTIME_KEYS:
            stored = rows.get("runtime_" + key)
            if stored is None:
                continue
            if key in ("db_path", "smtp_secret_path", "api_secret_path", "gateway_secret_path", "smtp_import_path"):
                settings[key] = resolve_path(stored, base) if stored else Path()
            elif key in ("host", "username"):
                settings[key] = stored
            elif key == "port":
                settings[key] = as_int(stored, settings.get("port") or 8010, 1, 65535)
            elif key == "context_hours":
                settings[key] = as_int(stored, settings.get(key) or 0, 0, 8760)
            elif key == "context_recent":
                settings[key] = as_int(stored, settings.get(key) or 8, 1, 50)
            elif key == "context_chars":
                settings[key] = as_int(stored, settings.get(key) or 12000, 500, 20000)
            else:
                settings[key] = as_int(stored, settings.get(key) or 1, 1)
        if settings.get("api_secret_path"):
            settings["api_key"] = load_log_api_key(settings["api_secret_path"], settings.get("api_key") or "")
        self.runtime = settings
        return settings

    def public_runtime(self):
        base = self.runtime.get("base_dir") or ROOT
        data = {}
        for key in RUNTIME_KEYS:
            value = self.runtime.get(key)
            if key in ("db_path", "smtp_secret_path", "api_secret_path", "gateway_secret_path", "smtp_import_path"):
                data[key] = display_path(value, base) if value else ""
            else:
                data[key] = value
        return data

    def save_runtime(self, payload):
        base = self.runtime.get("base_dir") or ROOT
        updated = {}
        host = str(payload.get("host") or "").strip()
        if not host or any(ord(ch) < 32 for ch in host):
            raise ValueError("enter a listen host")
        updated["host"] = host
        updated["port"] = as_int(payload.get("port"), 0, 1, 65535)
        if updated["port"] < 1:
            raise ValueError("enter a valid listen port")
        for key in ("db_path", "smtp_secret_path", "api_secret_path", "gateway_secret_path"):
            value = str(payload.get(key) or "").strip()
            if not value or "\x00" in value:
                raise ValueError("enter a valid %s" % key.replace("_", " "))
            updated[key] = value
        updated["smtp_import_path"] = str(payload.get("smtp_import_path") or "").strip()
        username = str(self.get_account().get("username") or self.runtime.get("username") or "").strip()
        if username:
            updated["username"] = username
        limits = {
            "session_ttl_sec": (60, None),
            "reset_ttl_sec": (60, None),
            "reset_code_length": (4, 12),
            "reset_max_attempts": (1, None),
            "login_limit": (1, None),
            "login_window_sec": (1, None),
            "forgot_limit": (1, None),
            "forgot_window_sec": (1, None),
            "reset_limit": (1, None),
            "reset_window_sec": (1, None),
            "max_body_bytes": (1024, None),
            "max_text": (100, None),
        }
        for key, (minimum, maximum) in limits.items():
            updated[key] = as_int(payload.get(key), 0, minimum, maximum)
            if updated[key] < minimum:
                raise ValueError("enter a valid %s" % key.replace("_", " "))
        restart_required = any(
            str(updated[key]) != str(display_path(self.runtime.get(key), base) if key == "db_path" else self.runtime.get(key))
            for key in RESTART_KEYS
        )
        with self.lock, self.connect() as conn:
            for key, value in updated.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    ("runtime_" + key, str(value)),
                )
            if username:
                conn.execute("UPDATE users SET username = ?", (username,))
        for key, value in updated.items():
            if key in ("db_path", "smtp_secret_path", "api_secret_path", "gateway_secret_path", "smtp_import_path"):
                self.runtime[key] = resolve_path(value, base) if value else Path()
            else:
                self.runtime[key] = value
        if self.runtime.get("api_secret_path"):
            self.runtime["api_key"] = load_log_api_key(self.runtime["api_secret_path"], self.runtime.get("api_key") or "")
        result = self.public_runtime()
        result["restart_required"] = restart_required
        return result

    def get_memory_settings(self):
        return {
            "context_hours": int(self.runtime.get("context_hours") or 0),
            "context_recent": int(self.runtime.get("context_recent") or 8),
        }

    def save_memory_settings(self, payload):
        hours = as_int(payload.get("context_hours"), -1, 0, 8760)
        recent = as_int(payload.get("context_recent"), 0, 1, 50)
        if hours < 0:
            raise ValueError("enter how recent the AI should read logs, in hours")
        if recent < 1:
            raise ValueError("enter how many logs the AI should read")
        with self.lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("runtime_context_hours", str(hours)),
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("runtime_context_recent", str(recent)),
            )
        self.runtime["context_hours"] = hours
        self.runtime["context_recent"] = recent
        return self.get_memory_settings()

    def _setting_map(self):
        with self.lock, self.connect() as conn:
            return {
                item["key"]: item["value"]
                for item in conn.execute("SELECT key, value FROM settings").fetchall()
            }

    def _write_settings(self, values):
        with self.lock, self.connect() as conn:
            for key, value in values.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str(value)),
                )

    def default_model_tools(self):
        from tool_registry import default_schemas

        return default_schemas()

    def default_system_prompt(self):
        from glasses_agent import SYSTEM_PROMPT

        return SYSTEM_PROMPT.strip()

    def _gateway_defaults(self):
        config_path = Path(self.runtime.get("config_path") or self.defaults.get("config_path") or (ROOT / "config.yaml"))
        data = {}
        if config_path.is_file():
            data = yaml.safe_load(config_path.read_text()) or {}
        models = data.get("models") or {}
        backend = data.get("backend") or {}
        generation = data.get("generation") or {}
        extra = generation.get("extra_body") or {}
        kwargs = extra.get("chat_template_kwargs") or {}
        aliases = models.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [part.strip() for part in aliases.split(",") if part.strip()]
        return {
            "model_id": str(models.get("id") or "local-model"),
            "aliases": [str(item) for item in aliases if item],
            "model_path": str(backend.get("model_path") or ""),
            "dtype": str(backend.get("dtype") or "bfloat16"),
            "context_size": as_int(backend.get("context_size"), 8192, 512, 131072),
            "gateway_temperature": float(generation.get("temperature") or 0.2),
            "gateway_max_tokens": as_int(generation.get("max_tokens"), 2000, 32, 8192),
            "enable_thinking": bool(kwargs.get("enable_thinking", False)),
        }

    def _normalize_tools(self, raw):
        from tool_registry import load_tools, merge_saved_tools

        defaults = {item["function"]["name"]: item for item in self.default_model_tools()}
        if not isinstance(raw, list):
            raise ValueError("tools must be a list")
        if not raw:
            return []
        seen = set()
        cleaned = []
        for item in raw:
            if not isinstance(item, dict):
                raise ValueError("each tool must be an object")
            function = item.get("function") if isinstance(item.get("function"), dict) else item
            name = str(function.get("name") or "").strip()
            if name not in defaults:
                raise ValueError("unknown tool: %s" % name)
            if name in seen:
                raise ValueError("duplicate tool: %s" % name)
            seen.add(name)
            parameters = function.get("parameters")
            if isinstance(parameters, str):
                try:
                    parameters = json.loads(parameters)
                except json.JSONDecodeError:
                    raise ValueError("tool parameters must be valid JSON: %s" % name)
            if not isinstance(parameters, dict):
                parameters = defaults[name]["function"].get("parameters") or {"type": "object", "properties": {}}
            cleaned.append(
                {
                    "type": "function",
                    "enabled": bool(item.get("enabled", True)),
                    "folder": defaults[name].get("folder") or "",
                    "function": {
                        "name": name,
                        "description": str(function.get("description") or defaults[name]["function"].get("description") or "").strip(),
                        "parameters": parameters,
                    },
                }
            )
        return merge_saved_tools(cleaned)

    def import_model_tool_zip(self, data, filename=""):
        from tool_registry import import_tool_zip

        import_tool_zip(data, filename)
        tools = self.get_model_settings()["tools"]
        self._write_settings({"model_tools": json.dumps(tools, ensure_ascii=False)})
        return self.get_model_settings()

    def remove_model_tool(self, name):
        from tool_registry import remove_tool

        remove_tool(name)
        tools = self.get_model_settings()["tools"]
        self._write_settings({"model_tools": json.dumps(tools, ensure_ascii=False)})
        return self.get_model_settings()

    def get_model_settings(self):
        rows = self._setting_map()
        gateway = self._gateway_defaults()
        tools_raw = rows.get("model_tools")
        try:
            tools = self._normalize_tools(json.loads(tools_raw)) if tools_raw else self.default_model_tools()
        except (ValueError, json.JSONDecodeError, TypeError):
            tools = self.default_model_tools()
        aliases = rows.get("model_aliases")
        if aliases:
            gateway["aliases"] = [part.strip() for part in aliases.split(",") if part.strip()]
        return {
            "system_prompt": rows.get("model_system_prompt") or self.default_system_prompt(),
            "tools": tools,
            "reply_chars": as_int(rows.get("model_reply_chars"), 350, 50, 2000),
            "max_tool_rounds": as_int(rows.get("model_max_tool_rounds"), 3, 1, 10),
            "command_timeout_sec": as_int(rows.get("model_command_timeout_sec"), 12, 1, 120),
            "reply_budget_sec": as_int(rows.get("model_reply_budget_sec"), 22, 5, 120),
            "temperature": float(rows.get("model_temperature") or 0.1),
            "max_tokens": as_int(rows.get("model_max_tokens"), 512, 32, 4096),
            "context_chars": int(self.runtime.get("context_chars") or 12000),
            "model_id": rows.get("model_id") or gateway["model_id"],
            "aliases": gateway["aliases"] if not aliases else [part.strip() for part in aliases.split(",") if part.strip()],
            "model_path": rows.get("model_path") or gateway["model_path"],
            "dtype": rows.get("model_dtype") or gateway["dtype"],
            "context_size": as_int(rows.get("model_context_size"), gateway["context_size"], 512, 131072),
            "gateway_temperature": float(rows.get("model_gateway_temperature") or gateway["gateway_temperature"]),
            "gateway_max_tokens": as_int(rows.get("model_gateway_max_tokens"), gateway["gateway_max_tokens"], 32, 8192),
            "enable_thinking": (
                rows.get("model_enable_thinking") == "1"
                if "model_enable_thinking" in rows
                else gateway["enable_thinking"]
            ),
        }

    def save_model_settings(self, payload):
        prompt = str(payload.get("system_prompt") or "").strip()
        if not prompt:
            raise ValueError("system prompt is required")
        max_text = int(self.runtime.get("max_text") or 20000)
        if len(prompt) > max_text:
            raise ValueError("system prompt is too long")
        tools = self._normalize_tools(payload.get("tools"))
        current = self.get_model_settings()
        aliases = payload.get("aliases")
        if isinstance(aliases, str):
            aliases = [part.strip() for part in aliases.split(",") if part.strip()]
        if not isinstance(aliases, list) or not aliases:
            aliases = current["aliases"]
        values = {
            "model_system_prompt": prompt,
            "model_tools": json.dumps(tools, ensure_ascii=False),
            "model_reply_chars": as_int(payload.get("reply_chars"), current["reply_chars"], 50, 2000),
            "model_max_tool_rounds": as_int(payload.get("max_tool_rounds"), current["max_tool_rounds"], 1, 10),
            "model_command_timeout_sec": as_int(payload.get("command_timeout_sec"), current["command_timeout_sec"], 1, 120),
            "model_reply_budget_sec": as_int(payload.get("reply_budget_sec"), current["reply_budget_sec"], 5, 120),
            "model_temperature": float(payload.get("temperature") if payload.get("temperature") is not None else current["temperature"]),
            "model_max_tokens": as_int(payload.get("max_tokens"), current["max_tokens"], 32, 4096),
            "runtime_context_chars": as_int(payload.get("context_chars"), current["context_chars"], 500, 20000),
            "model_id": str(payload.get("model_id") or current["model_id"]).strip() or current["model_id"],
            "model_aliases": ",".join(str(item).strip() for item in aliases if str(item).strip()),
            "model_path": str(payload.get("model_path") or current["model_path"]).strip(),
            "model_dtype": str(payload.get("dtype") or current["dtype"]).strip() or current["dtype"],
            "model_context_size": as_int(payload.get("context_size"), current["context_size"], 512, 131072),
            "model_gateway_temperature": float(
                payload.get("gateway_temperature")
                if payload.get("gateway_temperature") is not None
                else current["gateway_temperature"]
            ),
            "model_gateway_max_tokens": as_int(payload.get("gateway_max_tokens"), current["gateway_max_tokens"], 32, 8192),
            "model_enable_thinking": "1" if payload.get("enable_thinking") else "0",
        }
        if values["model_temperature"] < 0 or values["model_temperature"] > 2:
            raise ValueError("temperature must be between 0 and 2")
        if values["model_gateway_temperature"] < 0 or values["model_gateway_temperature"] > 2:
            raise ValueError("gateway temperature must be between 0 and 2")
        if not values["model_path"]:
            raise ValueError("model path is required")
        self._write_settings(values)
        self.runtime["context_chars"] = int(values["runtime_context_chars"])
        result = self.get_model_settings()
        result["restart_required"] = any(
            [
                result["model_id"] != current["model_id"],
                result["aliases"] != current["aliases"],
                result["model_path"] != current["model_path"],
                result["dtype"] != current["dtype"],
                result["context_size"] != current["context_size"],
                result["gateway_temperature"] != current["gateway_temperature"],
                result["gateway_max_tokens"] != current["gateway_max_tokens"],
                result["enable_thinking"] != current["enable_thinking"],
            ]
        )
        return result

    def usage(self):
        with self.lock, self.connect() as conn:
            conversation_count = conn.execute("SELECT COUNT(*) AS n FROM conversations").fetchone()["n"]
            knowledge_count = conn.execute("SELECT COUNT(*) AS n FROM knowledge").fetchone()["n"]
            log_bytes = conn.execute(
                """
                SELECT COALESCE(SUM(
                    LENGTH(created_at) + LENGTH(source) + LENGTH(user_text) +
                    LENGTH(assistant_text) + LENGTH(tools) + LENGTH(summary)
                ), 0) AS n FROM conversations
                """
            ).fetchone()["n"]
        db_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        return {
            "conversation_count": conversation_count,
            "knowledge_count": knowledge_count,
            "log_bytes": int(log_bytes or 0),
            "db_bytes": int(db_bytes),
        }

    def _delete_conversation_ids(self, conn, ids):
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        conn.execute("DELETE FROM conversations WHERE id IN (%s)" % placeholders, ids)
        conn.execute("DELETE FROM conversations_fts WHERE rowid IN (%s)" % placeholders, ids)
        return len(ids)

    def enforce_retention(self):
        deleted_age = 0
        deleted_size = 0
        with self.lock, self.connect() as conn:
            retention_days = float(self._setting(conn, "retention_days", "0") or 0)
            max_size_mb = float(self._setting(conn, "max_size_mb", "0") or 0)
            if retention_days > 0:
                cutoff = time.strftime(
                    "%Y-%m-%d %H:%M:%S",
                    time.localtime(time.time() - retention_days * 86400),
                )
                ids = [
                    row["id"]
                    for row in conn.execute(
                        "SELECT id FROM conversations WHERE created_at < ?",
                        (cutoff,),
                    ).fetchall()
                ]
                deleted_age = self._delete_conversation_ids(conn, ids)
            if max_size_mb > 0:
                limit_bytes = int(max_size_mb * 1024 * 1024)
                while True:
                    log_bytes = conn.execute(
                        """
                        SELECT COALESCE(SUM(
                            LENGTH(created_at) + LENGTH(source) + LENGTH(user_text) +
                            LENGTH(assistant_text) + LENGTH(tools) + LENGTH(summary)
                        ), 0) AS n FROM conversations
                        """
                    ).fetchone()["n"]
                    if int(log_bytes or 0) <= limit_bytes:
                        break
                    row = conn.execute(
                        "SELECT id FROM conversations ORDER BY id ASC LIMIT 1"
                    ).fetchone()
                    if not row:
                        break
                    deleted_size += self._delete_conversation_ids(conn, [row["id"]])
        if deleted_age or deleted_size:
            self._vacuum()
        return {
            "age": deleted_age,
            "size": deleted_size,
            "total": deleted_age + deleted_size,
        }

    def _vacuum(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            conn.isolation_level = None
            conn.execute("VACUUM")
        finally:
            conn.close()

    def add_conversation(self, payload):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        max_text = int(self.runtime.get("max_text") or 20000)
        user_text = clean_text(payload.get("user_text"), max_text, "user_text")
        assistant_text = clean_text(payload.get("assistant_text"), max_text, "assistant_text")
        if not user_text or not assistant_text:
            raise ValueError("user_text and assistant_text are required")
        tools = payload.get("tools") or ""
        if isinstance(tools, (list, dict)):
            tools = json.dumps(tools, ensure_ascii=False)
        tools = clean_text(tools, max_text, "tools", allow_empty=True)
        summary = clean_text(payload.get("summary"), 500, "summary", allow_empty=True) or (
            "User asked: %s | AI replied: %s" % (user_text[:180], assistant_text[:180])
        )
        source = clean_text(payload.get("source") or "glasses", 40, "source")
        with self.lock, self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO conversations (created_at, source, user_text, assistant_text, tools, summary)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (now, source, user_text, assistant_text, str(tools), summary),
            )
            row_id = cur.lastrowid
            conn.execute(
                "INSERT INTO conversations_fts (rowid, user_text, assistant_text, tools, summary) VALUES (?, ?, ?, ?, ?)",
                (row_id, user_text, assistant_text, str(tools), summary),
            )
        self.enforce_retention()
        return self.get_conversation(row_id)

    def update_conversation(self, row_id, payload):
        current = self.get_conversation(row_id)
        if not current:
            raise ValueError("conversation not found")
        max_text = int(self.runtime.get("max_text") or 20000)
        user_text = clean_text(payload.get("user_text"), max_text, "user_text")
        assistant_text = clean_text(payload.get("assistant_text"), max_text, "assistant_text")
        if not user_text or not assistant_text:
            raise ValueError("user_text and assistant_text are required")
        tools = payload.get("tools") or ""
        if isinstance(tools, (list, dict)):
            tools = json.dumps(tools, ensure_ascii=False)
        tools = clean_text(tools, max_text, "tools", allow_empty=True)
        summary = clean_text(payload.get("summary"), 500, "summary", allow_empty=True) or (
            "User asked: %s | AI replied: %s" % (user_text[:180], assistant_text[:180])
        )
        with self.lock, self.connect() as conn:
            conn.execute(
                """
                UPDATE conversations
                SET user_text = ?, assistant_text = ?, tools = ?, summary = ?
                WHERE id = ?
                """,
                (user_text, assistant_text, str(tools), summary, row_id),
            )
            conn.execute("DELETE FROM conversations_fts WHERE rowid = ?", (row_id,))
            conn.execute(
                "INSERT INTO conversations_fts (rowid, user_text, assistant_text, tools, summary) VALUES (?, ?, ?, ?, ?)",
                (row_id, user_text, assistant_text, str(tools), summary),
            )
        return self.get_conversation(row_id)

    def delete_conversation(self, row_id):
        current = self.get_conversation(row_id)
        if not current:
            raise ValueError("conversation not found")
        with self.lock, self.connect() as conn:
            self._delete_conversation_ids(conn, [row_id])
        return True

    def get_conversation(self, row_id):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM conversations WHERE id = ?", (row_id,)).fetchone()
        return dict(row) if row else None

    def _paged_conversations(self, conn, query, page, page_size):
        query = (query or "").strip()
        offset = (page - 1) * page_size
        if query:
            match = fts_query(query)
            rows = []
            total = 0
            if match:
                try:
                    total = conn.execute(
                        "SELECT COUNT(*) AS n FROM conversations_fts WHERE conversations_fts MATCH ?",
                        (match,),
                    ).fetchone()["n"]
                    rows = conn.execute(
                        """
                        SELECT conversations.* FROM conversations_fts
                        JOIN conversations ON conversations.id = conversations_fts.rowid
                        WHERE conversations_fts MATCH ?
                        ORDER BY conversations.id DESC LIMIT ? OFFSET ?
                        """,
                        (match, page_size, offset),
                    ).fetchall()
                except sqlite3.OperationalError:
                    total = 0
                    rows = []
            if not total:
                like = like_contains(query)
                total = conn.execute(
                    """
                    SELECT COUNT(*) AS n FROM conversations
                    WHERE user_text LIKE ? ESCAPE '\\' OR assistant_text LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' OR tools LIKE ? ESCAPE '\\'
                    """,
                    (like, like, like, like),
                ).fetchone()["n"]
                rows = conn.execute(
                    """
                    SELECT * FROM conversations
                    WHERE user_text LIKE ? ESCAPE '\\' OR assistant_text LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' OR tools LIKE ? ESCAPE '\\'
                    ORDER BY id DESC LIMIT ? OFFSET ?
                    """,
                    (like, like, like, like, page_size, offset),
                ).fetchall()
        else:
            total = conn.execute("SELECT COUNT(*) AS n FROM conversations").fetchone()["n"]
            rows = conn.execute(
                "SELECT * FROM conversations ORDER BY id DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
        total_pages = max(1, (int(total) + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
            return self._paged_conversations(conn, query, page, page_size)
        return {
            "conversations": [dict(row) for row in rows],
            "page": page,
            "page_size": page_size,
            "total": int(total),
            "total_pages": total_pages,
            "query": query,
        }

    def list_conversations(self, page=1, page_size=10, query=""):
        self.enforce_retention()
        with self.lock, self.connect() as conn:
            return self._paged_conversations(conn, query, page, page_size)

    def search_conversations_with_ai(self, query, page=1, page_size=10):
        query = (query or "").strip()
        page = max(1, int(page or 1))
        page_size = min(100, max(1, int(page_size or 10)))
        if not query:
            result = self.list_conversations(page, page_size, "")
            result["mode"] = "all"
            return result
        if self.ai_search_cache.get("query") != query:
            ids = self._ask_local_ai_for_log_ids(query)
            self.ai_search_cache = {"query": query, "ids": ids}
        ids = list(self.ai_search_cache.get("ids") or [])
        total = len(ids)
        total_pages = max(1, (total + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
        offset = (page - 1) * page_size
        page_ids = ids[offset:offset + page_size]
        rows = []
        if page_ids:
            placeholders = ",".join("?" for _ in page_ids)
            with self.lock, self.connect() as conn:
                found = {
                    row["id"]: dict(row)
                    for row in conn.execute(
                        "SELECT * FROM conversations WHERE id IN (%s)" % placeholders,
                        page_ids,
                    ).fetchall()
                }
            rows = [found[row_id] for row_id in page_ids if row_id in found]
        return {
            "conversations": rows,
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
            "query": query,
            "mode": "ai",
        }

    def _conversation_catalog_for_search(self):
        self.enforce_retention()
        with self.lock, self.connect() as conn:
            rows = conn.execute(
                "SELECT id, created_at, user_text, assistant_text, tools FROM conversations ORDER BY id DESC LIMIT 300"
            ).fetchall()
        lines = []
        for row in rows:
            user = redact_saved_secrets(row["user_text"] or "").replace("\n", " ")
            ai = redact_conversation_secrets(row["assistant_text"] or "", self).replace("\n", " ")
            tools = redact_saved_secrets(row["tools"] or "").replace("\n", " ")
            if len(user) > 180:
                user = user[:180]
            if len(ai) > 120:
                ai = ai[:120]
            if len(tools) > 80:
                tools = tools[:80]
            lines.append(
                "id=%s | %s | User: %s | AI: %s | Tools: %s"
                % (row["id"], row["created_at"], user, ai, tools)
            )
        kept_rows = [dict(row) for row in rows]
        while lines and len("\n".join(lines)) > 12000:
            lines.pop()
            kept_rows.pop()
        return kept_rows, "\n".join(lines)

    def _ask_local_ai_for_log_ids(self, query):
        rows, catalog = self._conversation_catalog_for_search()
        known = {int(row["id"]) for row in rows}
        if not known:
            return []
        prompt = (
            "Find the conversation log records that are relevant to the search query.\n"
            "Search query:\n%s\n\n"
            "Log records:\n%s\n\n"
            "Return only a JSON array of matching log ids, most relevant first. "
            "Example: [12, 7]. If none match, return []."
        ) % (query, catalog)
        text = self._call_local_ai(prompt)
        ids = []
        match = re.search(r"\[[\d,\s]*\]", text or "")
        raw_ids = []
        parsed_ok = False
        if match:
            try:
                parsed = json.loads(match.group(0))
                if isinstance(parsed, list):
                    raw_ids = parsed
                    parsed_ok = True
            except json.JSONDecodeError:
                parsed_ok = False
        if not parsed_ok:
            raw_ids = re.findall(r"id\s*[=:]\s*(\d+)", text or "", flags=re.I)
        for item in raw_ids:
            try:
                row_id = int(item)
            except (TypeError, ValueError):
                continue
            if row_id in known and row_id not in ids:
                ids.append(row_id)
        return ids

    def chat_with_local_ai(self, message):
        text = str(message or "").strip()
        if not text:
            raise ValueError("message is required")
        max_text = int(self.runtime.get("max_text") or 20000)
        if len(text) > max_text:
            raise ValueError("message is too long")
        gateway_url = str(self.runtime.get("gateway_url") or "http://127.0.0.1:8000").rstrip("/")
        model = str(self.runtime.get("gateway_model") or "qwen")
        key = read_secret_file(self.runtime.get("gateway_secret_path"))
        if not key:
            raise ValueError("gateway API key is not set")
        payload = json.dumps(
            {
                "model": model,
                "messages": [{"role": "user", "content": text}],
            }
        ).encode()
        req = Request(
            gateway_url + "/website-chat",
            data=payload,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(req, timeout=180) as response:
                body = json.loads(response.read().decode())
        except Exception as exc:
            raise ValueError("local AI chat failed: %s" % exc)
        reply = str((((body.get("choices") or [{}])[0].get("message") or {}).get("content") or "")).strip()
        if not reply:
            raise ValueError("local AI returned an empty reply")
        return {"reply": reply}

    def _call_local_ai(self, prompt):
        gateway_url = str(self.runtime.get("gateway_url") or "http://127.0.0.1:8000").rstrip("/")
        model = str(self.runtime.get("gateway_model") or "qwen")
        key = read_secret_file(self.runtime.get("gateway_secret_path"))
        if not key:
            raise ValueError("gateway API key is not set")
        payload = json.dumps(
            {
                "model": model,
                "temperature": 0.1,
                "max_tokens": 512,
                "messages": [
                    {
                        "role": "system",
                        "content": "You search conversation logs. Reply with only a JSON array of log ids.",
                    },
                    {"role": "user", "content": prompt},
                ],
            }
        ).encode()
        req = Request(
            gateway_url + "/v1/chat/completions",
            data=payload,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(req, timeout=90) as response:
                body = json.loads(response.read().decode())
        except Exception as exc:
            raise ValueError("local AI search failed: %s" % exc)
        message = ((body.get("choices") or [{}])[0].get("message") or {})
        return str(message.get("content") or "")

    def recent_conversations_for_ai(self):
        self.enforce_retention()
        limit = int(self.runtime.get("context_recent") or 8)
        hours = int(self.runtime.get("context_hours") or 0)
        with self.lock, self.connect() as conn:
            if hours > 0:
                cutoff = time.strftime(
                    "%Y-%m-%d %H:%M:%S",
                    time.localtime(time.time() - hours * 3600),
                )
                rows = conn.execute(
                    """
                    SELECT * FROM conversations
                    WHERE created_at >= ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (cutoff, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM conversations ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(row) for row in rows]

    def add_knowledge(self, payload):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        topic = clean_text(payload.get("topic") or "general", 80, "topic") or "general"
        title = clean_text(payload.get("title"), 200, "title")
        content = clean_text(payload.get("content"), int(self.runtime.get("max_text") or 20000), "content")
        tags = clean_text(payload.get("tags"), 200, "tags", allow_empty=True)
        if not title or not content:
            raise ValueError("title and content are required")
        with self.lock, self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO knowledge (created_at, updated_at, topic, title, content, tags)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (now, now, topic, title, content, tags),
            )
            row_id = cur.lastrowid
            conn.execute(
                "INSERT INTO knowledge_fts (rowid, topic, title, content, tags) VALUES (?, ?, ?, ?, ?)",
                (row_id, topic, title, content, tags),
            )
        return self.get_knowledge(row_id)

    def update_knowledge(self, row_id, payload):
        current = self.get_knowledge(row_id)
        if not current:
            raise ValueError("knowledge not found")
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        topic = clean_text(payload.get("topic") or "general", 80, "topic") or "general"
        title = clean_text(payload.get("title"), 200, "title")
        content = clean_text(payload.get("content"), int(self.runtime.get("max_text") or 20000), "content")
        tags = clean_text(payload.get("tags"), 200, "tags", allow_empty=True)
        if not title or not content:
            raise ValueError("title and content are required")
        with self.lock, self.connect() as conn:
            conn.execute(
                """
                UPDATE knowledge
                SET updated_at = ?, topic = ?, title = ?, content = ?, tags = ?
                WHERE id = ?
                """,
                (now, topic, title, content, tags, row_id),
            )
            conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (row_id,))
            conn.execute(
                "INSERT INTO knowledge_fts (rowid, topic, title, content, tags) VALUES (?, ?, ?, ?, ?)",
                (row_id, topic, title, content, tags),
            )
        return self.get_knowledge(row_id)

    def get_knowledge(self, row_id):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM knowledge WHERE id = ?", (row_id,)).fetchone()
        return dict(row) if row else None

    def view_log_file(self, raw_path, bases=None):
        requested = clean_view_path(raw_path)
        search_bases = []
        if isinstance(bases, list):
            for item in bases[:40]:
                try:
                    search_bases.append(clean_view_path(item))
                except ValueError:
                    continue
        search_bases.extend(knowledge_dir_bases(self))
        candidates = []
        given = Path(requested).expanduser()
        if given.is_absolute():
            candidates.append(given)
        else:
            for base in search_bases:
                base_path = Path(base).expanduser()
                if base_path.suffix and not base_path.is_dir():
                    base_path = base_path.parent
                candidates.append(base_path / given)
        seen = set()
        resolved = None
        denied = False
        for candidate in candidates:
            try:
                current = candidate.resolve()
            except OSError:
                continue
            key = str(current)
            if key in seen:
                continue
            seen.add(key)
            if path_is_denied(current, self):
                denied = True
                continue
            try:
                is_dir = current.is_dir()
                is_file = current.is_file()
            except OSError:
                denied = True
                continue
            if is_dir:
                return self._view_log_folder(current)
            if is_file:
                resolved = current
                break
        if resolved is None:
            if denied:
                raise ValueError("this file cannot be viewed")
            raise ValueError("file not found")
        suffix = resolved.suffix.lower()
        try:
            size = resolved.stat().st_size
        except OSError:
            raise ValueError("this file cannot be viewed")
        if suffix in IMAGE_TYPES:
            if size > MAX_VIEW_IMAGE_BYTES:
                raise ValueError("image is too large to view")
            try:
                data = resolved.read_bytes()
            except OSError:
                raise ValueError("this file cannot be viewed")
            content_type = image_content_type(resolved, data)
            if not content_type:
                raise ValueError("this file type cannot be viewed")
            return {
                "kind": "image",
                "path": str(resolved),
                "content_type": content_type,
                "data": data,
            }
        if size > MAX_VIEW_TEXT_BYTES:
            raise ValueError("text file is too large to view")
        try:
            data = resolved.read_bytes()
        except OSError:
            raise ValueError("this file cannot be viewed")
        if b"\x00" in data:
            raise ValueError("this file type cannot be viewed")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            if suffix in TEXT_SUFFIXES:
                text = data.decode("utf-8", errors="replace")
            else:
                raise ValueError("this file type cannot be viewed")
        if len(text) > 200000:
            text = text[:200000] + "\n\n[truncated]"
        return {"kind": "text", "path": str(resolved), "text": text}

    def _view_log_folder(self, folder):
        entries = []
        truncated = False
        try:
            children = sorted(folder.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
        except OSError:
            raise ValueError("this file cannot be viewed")
        for item in children:
            try:
                resolved = item.resolve()
            except OSError:
                continue
            if path_is_denied(resolved, self):
                continue
            try:
                kind = "dir" if resolved.is_dir() else "file" if resolved.is_file() else ""
            except OSError:
                continue
            if not kind:
                continue
            entries.append({"name": item.name, "kind": kind})
            if len(entries) >= 200:
                truncated = True
                break
        return {
            "kind": "folder",
            "path": str(folder),
            "entries": entries,
            "truncated": truncated,
        }

    def _paged_knowledge(self, conn, query, page, page_size):
        query = (query or "").strip()
        offset = (page - 1) * page_size
        if query:
            match = fts_query(query)
            rows = []
            total = 0
            if match:
                try:
                    total = conn.execute(
                        "SELECT COUNT(*) AS n FROM knowledge_fts WHERE knowledge_fts MATCH ?",
                        (match,),
                    ).fetchone()["n"]
                    rows = conn.execute(
                        """
                        SELECT knowledge.* FROM knowledge_fts
                        JOIN knowledge ON knowledge.id = knowledge_fts.rowid
                        WHERE knowledge_fts MATCH ?
                        ORDER BY knowledge.id DESC LIMIT ? OFFSET ?
                        """,
                        (match, page_size, offset),
                    ).fetchall()
                except sqlite3.OperationalError:
                    total = 0
                    rows = []
            if not total:
                like = like_contains(query)
                total = conn.execute(
                    """
                    SELECT COUNT(*) AS n FROM knowledge
                    WHERE topic LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\'
                    """,
                    (like, like, like, like),
                ).fetchone()["n"]
                rows = conn.execute(
                    """
                    SELECT * FROM knowledge
                    WHERE topic LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\'
                    ORDER BY id DESC LIMIT ? OFFSET ?
                    """,
                    (like, like, like, like, page_size, offset),
                ).fetchall()
        else:
            total = conn.execute("SELECT COUNT(*) AS n FROM knowledge").fetchone()["n"]
            rows = conn.execute(
                "SELECT * FROM knowledge ORDER BY id DESC LIMIT ? OFFSET ?",
                (page_size, offset),
            ).fetchall()
        total_pages = max(1, (int(total) + page_size - 1) // page_size) if total else 1
        if page > total_pages:
            page = total_pages
            return self._paged_knowledge(conn, query, page, page_size)
        return {
            "knowledge": [dict(row) for row in rows],
            "page": page,
            "page_size": page_size,
            "total": int(total),
            "total_pages": total_pages,
            "query": query,
        }

    def list_knowledge(self, page=1, page_size=10, query=""):
        with self.lock, self.connect() as conn:
            return self._paged_knowledge(conn, query, page, page_size)

    def delete_knowledge(self, row_id):
        current = self.get_knowledge(row_id)
        if not current:
            raise ValueError("knowledge not found")
        with self.lock, self.connect() as conn:
            conn.execute("DELETE FROM knowledge WHERE id = ?", (row_id,))
            conn.execute("DELETE FROM knowledge_fts WHERE rowid = ?", (row_id,))
        return True

    def search(self, query, limit=8):
        conversations = self.list_conversations(page=1, page_size=limit, query=query)["conversations"]
        knowledge = self.list_knowledge(page=1, page_size=limit, query=query)["knowledge"]
        results = []
        for item in knowledge:
            item = dict(item)
            item["kind"] = "knowledge"
            results.append(item)
        for item in conversations:
            item = dict(item)
            item["kind"] = "conversation"
            results.append(item)
        return {
            "query": query,
            "knowledge": knowledge,
            "conversations": conversations,
            "results": results,
        }

    def context_for_ai(self, query, limit_chars=None):
        query = (query or "").strip()
        if limit_chars is None:
            limit_chars = int(self.runtime.get("context_chars") or 12000)
        recent = self.recent_conversations_for_ai()
        knowledge = self.list_knowledge(page=1, page_size=50)["knowledge"]

        sections = []
        if recent:
            lines = ["Past conversations from the logging server, oldest first:"]
            for item in reversed(recent):
                lines.append(self._conversation_context_line(item))
            sections.append(lines)
        if knowledge:
            lines = ["Knowledge base:"]
            for item in knowledge:
                lines.append(
                    "- Topic: %s | Title: %s | Facts: %s"
                    % (item["topic"], item["title"], redact_saved_secrets(item["content"]))
                )
            sections.append(lines)

        text = "\n".join("\n".join(section) for section in sections).strip()
        if len(text) <= limit_chars:
            return text
        # Drop knowledge and older matches first so the newest past chat stays.
        while len(sections) > 1 and len("\n".join("\n".join(section) for section in sections)) > limit_chars:
            sections.pop()
        if sections and sections[0] and sections[0][0].startswith("Past conversations"):
            header, lines = sections[0][0], sections[0][1:]
            while lines and len("\n".join([header] + lines)) > limit_chars:
                lines.pop(0)
            sections[0] = [header] + lines
        text = "\n".join("\n".join(section) for section in sections).strip()
        return text

    def _conversation_context_line(self, item):
        line = "- Time: %s | User: %s | AI: %s" % (
            item.get("created_at") or "",
            redact_saved_secrets(item.get("user_text") or ""),
            redact_conversation_secrets(item.get("assistant_text") or "", self),
        )
        tools = redact_saved_secrets(item.get("tools") or "").strip()
        if tools and tools not in ("[]",):
            line += " | Tools: %s" % tools
        return line



    def ensure_auth_tables(self, conn):
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                username TEXT PRIMARY KEY,
                password_salt TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS reset_codes (
                email TEXT PRIMARY KEY,
                code_hash TEXT NOT NULL,
                expires_at REAL NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        columns = [item[1] for item in conn.execute("PRAGMA table_info(reset_codes)").fetchall()]
        if "attempts" not in columns:
            conn.execute("ALTER TABLE reset_codes ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
        existing = {
            item["key"]: item["value"]
            for item in conn.execute("SELECT key, value FROM settings").fetchall()
        }
        defaults = {
            "smtp_host": "",
            "smtp_port": "",
            "smtp_username": "",
            "smtp_from_addr": "",
            "smtp_use_ssl": "1",
        }
        for key, value in defaults.items():
            if key not in existing:
                conn.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (key, value))

    def get_smtp(self):
        with self.lock, self.connect() as conn:
            rows = {
                item["key"]: item["value"]
                for item in conn.execute("SELECT key, value FROM settings").fetchall()
            }
        port_text = str(rows.get("smtp_port") or "").strip()
        try:
            port = int(port_text) if port_text else 0
        except ValueError:
            port = 0
        return {
            "host": str(rows.get("smtp_host") or ""),
            "port": port,
            "username": str(rows.get("smtp_username") or ""),
            "from_addr": str(rows.get("smtp_from_addr") or ""),
            "use_ssl": (rows.get("smtp_use_ssl") or "1") != "0",
            "password_set": bool(load_smtp_password(self.runtime)),
        }

    def smtp_configured(self):
        smtp = self.get_smtp()
        return bool(
            str(smtp.get("host") or "").strip()
            and str(smtp.get("username") or "").strip()
            and str(smtp.get("from_addr") or "").strip()
            and int(smtp.get("port") or 0) > 0
            and load_smtp_password(self.runtime)
        )

    def reset_email_status(self):
        recovery_email_set = bool((self.get_account().get("email") or "").strip())
        smtp_configured = self.smtp_configured()
        return {
            "enabled": recovery_email_set and smtp_configured,
            "recovery_email_set": recovery_email_set,
            "smtp_configured": smtp_configured,
        }

    def save_smtp(self, payload):
        host = str(payload.get("host") or "").strip()
        username = str(payload.get("smtp_username") or "").strip()
        from_addr = str(payload.get("from_addr") or username).strip()
        if not re_hostname(host):
            raise ValueError("enter a valid SMTP host")
        if len(username) > 200 or any(ord(ch) < 32 for ch in username):
            raise ValueError("enter a valid SMTP username")
        try:
            port = int(payload.get("port") or 0)
        except (TypeError, ValueError):
            raise ValueError("enter a valid SMTP port")
        if not host:
            raise ValueError("enter the SMTP host")
        if port < 1 or port > 65535:
            raise ValueError("enter a valid SMTP port")
        if not username:
            raise ValueError("enter the SMTP username")
        if from_addr:
            normalize_email(from_addr)
        use_ssl = bool(payload.get("use_ssl", True))
        password = str(payload.get("password") or "")
        if password:
            secret_path = Path(self.runtime.get("smtp_secret_path") or "")
            secret_path.parent.mkdir(parents=True, exist_ok=True)
            secret_path.write_text(password)
            os.chmod(secret_path, 0o600)
        elif not load_smtp_password(self.runtime):
            raise ValueError("enter the SMTP password or authorization code")
        with self.lock, self.connect() as conn:
            for key, value in {
                "smtp_host": host,
                "smtp_port": str(port),
                "smtp_username": username,
                "smtp_from_addr": from_addr,
                "smtp_use_ssl": "1" if use_ssl else "0",
            }.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
        return self.get_smtp()

    def get_secrets_status(self):
        return {
            "gateway_api_key_set": bool(read_secret_file(self.runtime.get("gateway_secret_path"))),
            "logging_api_secret_set": bool(read_secret_file(self.runtime.get("api_secret_path"))),
        }

    def save_secrets(self, payload):
        gateway_key = str(payload.get("gateway_api_key") or "").strip()
        logging_secret = str(payload.get("logging_api_secret") or "").strip()
        if gateway_key:
            write_secret_file(self.runtime.get("gateway_secret_path"), gateway_key)
        if logging_secret:
            write_secret_file(self.runtime.get("api_secret_path"), logging_secret)
            self.runtime["api_key"] = logging_secret
        if not gateway_key and not logging_secret:
            raise ValueError("enter a gateway API key or logging API secret")
        return self.get_secrets_status()

    def get_user(self, username):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None

    def get_account(self):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT username, email FROM users LIMIT 1").fetchone()
        return dict(row) if row else {"username": "", "email": ""}

    def set_email(self, email):
        email = normalize_email(email)
        with self.lock, self.connect() as conn:
            conn.execute("UPDATE users SET email = ?", (email,))
        return self.get_account()

    def set_username(self, username):
        username = str(username or "").strip()
        if not username or len(username) > 80 or any(ord(ch) < 32 for ch in username):
            raise ValueError("enter a valid username")
        with self.lock, self.connect() as conn:
            conn.execute("UPDATE users SET username = ?", (username,))
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("runtime_username", username),
            )
        self.runtime["username"] = username
        return self.get_account()

    def needs_setup(self):
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT username FROM users LIMIT 1").fetchone()
        return row is None

    def ensure_default_account(self):
        if not self.needs_setup():
            return False
        username = str(self.runtime.get("seed_username") or self.defaults.get("seed_username") or "root").strip() or "root"
        self.create_account(username, "root")
        return True

    def create_account(self, username, password):
        username = str(username or "").strip()
        password = str(password or "")
        if not username or len(username) > 80 or any(ord(ch) < 32 for ch in username):
            raise ValueError("enter a valid username")
        if len(password) < 4 or len(password) > 200:
            raise ValueError("password must be 4 to 200 characters")
        if any(ord(ch) < 32 for ch in password):
            raise ValueError("password contains invalid characters")
        salt, digest = hash_password(password)
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT username FROM users LIMIT 1").fetchone()
            if row:
                raise ValueError("account already exists")
            conn.execute(
                "INSERT INTO users (username, password_salt, password_hash, email) VALUES (?, ?, ?, ?)",
                (username, salt, digest, ""),
            )
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("runtime_username", username),
            )
        self.runtime["username"] = username
        return True

    def verify_login(self, username, password):
        user = self.get_user(username)
        if not user:
            return False
        return check_password(password, user["password_salt"], user["password_hash"])

    def change_password(self, current_password, new_password):
        account = self.get_account()
        if not self.verify_login(account["username"], current_password):
            raise ValueError("current password is incorrect")
        self.set_password(new_password)

    def set_password(self, new_password):
        new_password = str(new_password or "")
        if len(new_password) < 4 or len(new_password) > 200:
            raise ValueError("password must be 4 to 200 characters")
        if any(ord(ch) < 32 for ch in new_password):
            raise ValueError("password contains invalid characters")
        salt, digest = hash_password(new_password)
        with self.lock, self.connect() as conn:
            conn.execute(
                "UPDATE users SET password_salt = ?, password_hash = ?",
                (salt, digest),
            )

    def recovery_email(self):
        saved = (self.get_account().get("email") or "").strip().lower()
        if not saved:
            raise ValueError("set a recovery email in Settings after login")
        if not self.smtp_configured():
            raise ValueError("set the SMTP server in Settings after login")
        return normalize_email(saved)

    def create_reset_code(self):
        email = self.recovery_email()
        length = int(self.runtime.get("reset_code_length") or 5)
        code = "".join(secrets.choice(string.ascii_uppercase) for _ in range(length))
        with self.lock, self.connect() as conn:
            conn.execute("DELETE FROM reset_codes")
            conn.execute(
                "INSERT INTO reset_codes (email, code_hash, expires_at, attempts) VALUES (?, ?, ?, 0)",
                (email, hash_code(code), time.time() + int(self.runtime.get("reset_ttl_sec") or 900)),
            )
        return email, code

    def consume_reset_code(self, code, new_password):
        email = self.recovery_email()
        code = str(code or "").strip().upper()
        length = int(self.runtime.get("reset_code_length") or 5)
        if len(code) != length or any(ch not in string.ascii_uppercase for ch in code):
            raise ValueError("code must be %s letters" % length)
        with self.lock, self.connect() as conn:
            row = conn.execute("SELECT * FROM reset_codes WHERE email = ?", (email,)).fetchone()
            if not row or row["expires_at"] < time.time():
                raise ValueError("invalid or expired code")
            if not hmac.compare_digest(row["code_hash"], hash_code(code)):
                attempts = int(row["attempts"] or 0) + 1
                if attempts >= int(self.runtime.get("reset_max_attempts") or 5):
                    conn.execute("DELETE FROM reset_codes WHERE email = ?", (email,))
                else:
                    conn.execute("UPDATE reset_codes SET attempts = ? WHERE email = ?", (attempts, email))
                raise ValueError("invalid or expired code")
            conn.execute("DELETE FROM reset_codes WHERE email = ?", (email,))
        self.set_password(new_password)
        return True


def redact_saved_secrets(text):
    lines = []
    for line in str(text or "").splitlines():
        if line.lower().startswith("password:"):
            lines.append("Password: saved for SSH. Do not ask the user and do not repeat it.")
        else:
            lines.append(line)
    return "\n".join(lines)


def redact_conversation_secrets(text, store):
    cleaned = str(text or "")
    try:
        with store.connect() as conn:
            rows = conn.execute("SELECT content FROM knowledge").fetchall()
    except Exception:
        return cleaned
    for row in rows:
        for line in str(row["content"] or "").splitlines():
            if line.lower().startswith("password:"):
                secret = line.split(":", 1)[1].strip()
                if secret:
                    cleaned = cleaned.replace(secret, "[saved password]")
    return cleaned


def fts_query(query):
    tokens = [token for token in "".join(ch if ch.isalnum() else " " for ch in query).split() if token]
    if not tokens:
        return ""
    return " OR ".join(tokens)


def like_contains(query):
    escaped = str(query or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return "%" + escaped + "%"


def clean_text(value, max_len, field, allow_empty=False):
    text = str(value or "").strip()
    if not text and not allow_empty:
        return ""
    if len(text) > max_len:
        raise ValueError("%s is too long" % field)
    if any(ord(ch) < 32 and ch not in "\n\t\r" for ch in text):
        raise ValueError("%s contains invalid characters" % field)
    return text


def re_hostname(host):
    host = str(host or "").strip()
    if not host or len(host) > 253:
        return False
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")
    return all(ch in allowed for ch in host) and ".." not in host and not host.startswith(".") and not host.endswith(".")


def secrets_equal(left, right):
    left = str(left or "")
    right = str(right or "")
    if not left or not right or len(left) != len(right):
        return False
    return hmac.compare_digest(left, right)


def read_secret_file(secret_path):
    path = Path(secret_path or "")
    if path and path.is_file():
        return path.read_text().strip()
    return ""


def write_secret_file(secret_path, value):
    path = Path(secret_path or "")
    if not path:
        raise ValueError("secret file path is missing")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(value))
    os.chmod(path, 0o600)


def load_log_api_key(secret_path, fallback=""):
    secret_path = Path(secret_path)
    if secret_path.exists():
        value = secret_path.read_text().strip()
        if value:
            return value
    key = secrets.token_urlsafe(32)
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    secret_path.write_text(key)
    os.chmod(secret_path, 0o600)
    return key or fallback



def hash_password(password, salt_hex=None):
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", str(password).encode(), salt, 120000)
    return salt.hex(), digest.hex()


def check_password(password, salt_hex, digest_hex):
    _, digest = hash_password(password, salt_hex)
    return hmac.compare_digest(digest, digest_hex)


def hash_code(code):
    return hashlib.sha256(str(code).strip().upper().encode()).hexdigest()


def normalize_email(email):
    email = str(email or "").strip().lower()
    if len(email) > 200 or any(ord(ch) < 32 for ch in email):
        raise ValueError("enter a valid email account")
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ValueError("enter a valid email account")
    return email


def load_smtp_password(settings):
    env = os.environ.get("GLASSES_SMTP_PASSWORD") or ""
    if env:
        return env
    secret_path = Path(settings.get("smtp_secret_path") or "")
    if secret_path and secret_path.exists():
        return secret_path.read_text().strip()
    import_path = Path(settings.get("smtp_import_path") or "")
    if import_path and import_path.exists():
        try:
            data = json.loads(import_path.read_text())
            cfg = data.get("pipelineConfig") or data
            for stage in cfg.get("stages") or []:
                for item in stage.get("configuration") or []:
                    if item.get("name") == "serverConfig.password" and item.get("value"):
                        secret_path.parent.mkdir(parents=True, exist_ok=True)
                        secret_path.write_text(str(item.get("value")))
                        os.chmod(secret_path, 0o600)
                        return str(item.get("value"))
        except Exception:
            return ""
    return ""


def send_reset_email(store, email, code):
    smtp = store.get_smtp()
    host = str(smtp.get("host") or "")
    port = int(smtp.get("port") or 465)
    username = str(smtp.get("username") or "")
    from_addr = str(smtp.get("from_addr") or username)
    password = load_smtp_password(store.runtime)
    if not host or not username or not password:
        raise ValueError("email sending is not configured")
    message = EmailMessage()
    message["Subject"] = "Glasses memory password reset code"
    message["From"] = from_addr
    message["To"] = email
    message.set_content(
        "Your Glasses memory password reset code is %s.\nThis code expires in %s minutes.\n"
        % (code, max(1, int(store.runtime.get("reset_ttl_sec") or 900) // 60))
    )
    if smtp.get("use_ssl", True):
        with smtplib.SMTP_SSL(host, port, timeout=20) as client:
            client.login(username, password)
            client.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=20) as client:
            client.starttls()
            client.login(username, password)
            client.send_message(message)


class RateLimiter:
    def __init__(self):
        self.lock = threading.Lock()
        self.hits = {}

    def allow(self, key, limit, window):
        now = time.time()
        with self.lock:
            stamps = [stamp for stamp in self.hits.get(key, []) if now - stamp < window]
            if len(stamps) >= limit:
                self.hits[key] = stamps
                return False
            stamps.append(now)
            self.hits[key] = stamps
            return True


class SessionStore:
    def __init__(self, settings):
        self.lock = threading.Lock()
        self.sessions = {}
        self.settings = settings

    def create(self):
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions[token] = time.time() + int(self.settings.get("session_ttl_sec") or 43200)
        return token

    def valid(self, token):
        if not token:
            return False
        with self.lock:
            expires = self.sessions.get(token)
            if not expires:
                return False
            if expires < time.time():
                self.sessions.pop(token, None)
                return False
            return True

    def drop(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def clear(self):
        with self.lock:
            self.sessions.clear()


def make_handler(settings, store, sessions, limiter, ssh_sessions):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            print("%s - %s" % (self.address_string(), fmt % args), flush=True)

        def client_ip(self):
            return self.client_address[0] if self.client_address else "unknown"

        def send_security_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")

        def send_json(self, code, payload):
            data = json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_security_headers()
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def send_bytes(self, code, data, content_type, extra_headers=None):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_security_headers()
            for key, value in (extra_headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def send_html(self, html):
            data = html.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_security_headers()
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def bearer_token(self):
            header = self.headers.get("Authorization") or ""
            kind, _, token = header.partition(" ")
            if kind.lower() == "bearer":
                return token.strip()
            return ""

        def session_ok(self):
            return sessions.valid(self.bearer_token())

        def agent_ok(self):
            return secrets_equal(self.bearer_token(), settings["api_key"])

        def authorized(self):
            return self.session_ok()

        def agent_or_session(self):
            return self.session_ok() or self.agent_ok()

        def read_zip_upload(self):
            content_type = self.headers.get("Content-Type") or ""
            if "multipart/form-data" not in content_type.lower():
                raise ValueError("select a .zip file")
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("invalid request")
            max_zip = 8 * 1024 * 1024
            if length <= 0 or length > max_zip + 8192:
                raise ValueError("zip file is too large")
            raw = self.rfile.read(length)
            from email.parser import BytesParser
            from email.policy import default

            message = BytesParser(policy=default).parsebytes(
                b"Content-Type: "
                + content_type.encode("utf-8", "replace")
                + b"\r\nMIME-Version: 1.0\r\n\r\n"
                + raw
            )
            if not message.is_multipart():
                raise ValueError("select a .zip file")
            for part in message.iter_parts():
                filename = part.get_filename() or ""
                if not filename:
                    continue
                if not filename.lower().endswith(".zip"):
                    raise ValueError("select a .zip file")
                data = part.get_payload(decode=True) or b""
                if not data:
                    raise ValueError("zip file is empty")
                if len(data) > max_zip:
                    raise ValueError("zip file is too large")
                return data, filename
            raise ValueError("select a .zip file")

        def read_json(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("invalid request")
            if length < 0 or length > int(settings.get("max_body_bytes") or 262144):
                raise ValueError("request is too large")
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("invalid request")
            return payload

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query)
            if path == "/":
                self.send_html(PAGE)
                return
            if path == "/health":
                self.send_json(200, {"status": "ok", "service": "glasses-memory"})
                return
            if path == "/api/setup":
                self.send_json(200, {"needs_setup": store.needs_setup()})
                return
            if path == "/api/forgot":
                self.send_json(200, store.reset_email_status())
                return
            if path == "/api/context":
                if not self.agent_or_session():
                    self.send_json(401, {"message": "login required"})
                    return
                text = store.context_for_ai((query.get("q") or [""])[0])
                self.send_json(200, {"query": (query.get("q") or [""])[0], "text": text})
                return
            if not self.authorized():
                self.send_json(401, {"message": "login required"})
                return
            if path == "/api/conversations":
                page, page_size, q = parse_page(query)
                self.send_json(200, store.list_conversations(page, page_size, q))
                return
            if path.startswith("/api/conversations/"):
                try:
                    row_id = int(path.rsplit("/", 1)[-1])
                except ValueError:
                    self.send_json(400, {"message": "invalid conversation"})
                    return
                row = store.get_conversation(row_id)
                if not row:
                    self.send_json(404, {"message": "conversation not found"})
                    return
                self.send_json(200, row)
                return
            if path == "/api/knowledge":
                page, page_size, q = parse_page(query)
                self.send_json(200, store.list_knowledge(page, page_size, q))
                return
            if path == "/api/search":
                self.send_json(200, store.search((query.get("q") or [""])[0]))
                return
            if path == "/api/settings":
                self.send_json(200, store.get_settings())
                return
            if path == "/api/account":
                self.send_json(200, store.get_account())
                return
            if path == "/api/smtp":
                data = store.get_smtp()
                data.pop("password_set", None)
                self.send_json(200, data)
                return
            if path == "/api/runtime":
                self.send_json(200, store.public_runtime())
                return
            if path == "/api/memory":
                self.send_json(200, store.get_memory_settings())
                return
            if path == "/api/model":
                self.send_json(200, store.get_model_settings())
                return
            if path == "/api/secrets":
                self.send_json(200, store.get_secrets_status())
                return
            self.send_json(404, {"message": "not found"})

        def do_POST(self):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            try:
                if path == "/api/tools/import":
                    if not self.authorized():
                        self.send_json(401, {"message": "login required"})
                        return
                    data, filename = self.read_zip_upload()
                    self.send_json(200, store.import_model_tool_zip(data, filename))
                    return
                payload = self.read_json()
                if path == "/api/setup":
                    if not store.needs_setup():
                        self.send_json(400, {"message": "account already exists"})
                        return
                    store.create_account(payload.get("username"), payload.get("password"))
                    self.send_json(200, {"token": sessions.create(), "username": str(payload.get("username") or "").strip()})
                    return
                if path == "/api/login":
                    if not limiter.allow("login:" + self.client_ip(), int(settings.get("login_limit") or 8), int(settings.get("login_window_sec") or 900)):
                        self.send_json(429, {"message": "too many login attempts"})
                        return
                    username = str(payload.get("username") or "").strip()
                    password = str(payload.get("password") or "")
                    if len(username) > 80 or len(password) > 200:
                        self.send_json(401, {"message": "invalid username or password"})
                        return
                    if not store.verify_login(username, password):
                        self.send_json(401, {"message": "invalid username or password"})
                        return
                    self.send_json(200, {"token": sessions.create(), "username": username})
                    return
                if path == "/api/forgot":
                    status = store.reset_email_status()
                    if not status["enabled"]:
                        self.send_json(400, {"message": "set a recovery email and SMTP server in Settings after login"})
                        return
                    if not limiter.allow("forgot:" + self.client_ip(), int(settings.get("forgot_limit") or 3), int(settings.get("forgot_window_sec") or 3600)):
                        self.send_json(429, {"message": "too many reset requests"})
                        return
                    email, code = store.create_reset_code()
                    send_reset_email(store, email, code)
                    self.send_json(200, {"status": "sent"})
                    return
                if path == "/api/reset":
                    if not limiter.allow("reset:" + self.client_ip(), int(settings.get("reset_limit") or 8), int(settings.get("reset_window_sec") or 900)):
                        self.send_json(429, {"message": "too many reset attempts"})
                        return
                    store.consume_reset_code(payload.get("code"), payload.get("password"))
                    sessions.clear()
                    self.send_json(200, {"status": "reset"})
                    return
                if path in ("/api/conversations", "/api/knowledge"):
                    if not self.agent_or_session():
                        self.send_json(401, {"message": "login required"})
                        return
                    if path == "/api/conversations":
                        self.send_json(200, store.add_conversation(payload))
                    else:
                        self.send_json(200, store.add_knowledge(payload))
                    return
                if not self.authorized():
                    self.send_json(401, {"message": "login required"})
                    return
                if path == "/api/logout":
                    ssh_sessions.drop_website(self.bearer_token())
                    sessions.drop(self.bearer_token())
                    self.send_json(200, {"status": "logged out"})
                    return
                if path == "/api/ssh/connect":
                    if not limiter.allow("ssh:" + self.client_ip(), 20, 900):
                        self.send_json(429, {"message": "too many ssh attempts"})
                        return
                    item = connect_ssh_server(payload)
                    ssh_id = ssh_sessions.create(self.bearer_token(), item)
                    self.send_json(
                        200,
                        {
                            "ssh_id": ssh_id,
                            "host": item["host"],
                            "username": item["username"],
                            "port": item["port"],
                        },
                    )
                    return
                if path == "/api/ssh/disconnect":
                    ssh_sessions.drop(str(payload.get("ssh_id") or ""), self.bearer_token())
                    self.send_json(200, {"status": "disconnected"})
                    return
                if path == "/api/settings":
                    self.send_json(200, store.save_settings(payload))
                    return
                if path == "/api/account":
                    if "username" in payload:
                        store.set_username(payload.get("username"))
                    if "email" in payload:
                        store.set_email(payload.get("email"))
                    self.send_json(200, store.get_account())
                    return
                if path == "/api/password":
                    store.change_password(payload.get("current_password"), payload.get("new_password"))
                    self.send_json(200, {"status": "updated"})
                    return
                if path == "/api/smtp":
                    self.send_json(200, store.save_smtp(payload))
                    return
                if path == "/api/runtime":
                    self.send_json(200, store.save_runtime(payload))
                    return
                if path == "/api/secrets":
                    self.send_json(200, store.save_secrets(payload))
                    return
                if path == "/api/memory":
                    self.send_json(200, store.save_memory_settings(payload))
                    return
                if path == "/api/model":
                    self.send_json(200, store.save_model_settings(payload))
                    return
                if path == "/api/chat":
                    self.send_json(200, store.chat_with_local_ai(payload.get("message")))
                    return
                if path == "/api/file":
                    ssh_id = str(payload.get("ssh_id") or "").strip()
                    if ssh_id:
                        item = ssh_sessions.get(ssh_id, self.bearer_token())
                        if not item:
                            raise ValueError("ssh session expired")
                        result = view_remote_file(item, payload.get("path") or "/")
                    else:
                        result = store.view_log_file(payload.get("path"), payload.get("bases"))
                    if result["kind"] == "image":
                        self.send_bytes(
                            200,
                            result["data"],
                            result["content_type"],
                            {"X-File-Path": result["path"]},
                        )
                    elif result["kind"] == "folder":
                        self.send_json(
                            200,
                            {
                                "kind": "folder",
                                "path": result["path"],
                                "entries": result["entries"],
                                "truncated": result["truncated"],
                            },
                        )
                    else:
                        self.send_json(200, {"kind": "text", "path": result["path"], "text": result["text"]})
                    return
                if path == "/api/conversations/search":
                    self.send_json(
                        200,
                        store.search_conversations_with_ai(
                            payload.get("q"),
                            payload.get("page") or 1,
                            payload.get("page_size") or 10,
                        ),
                    )
                    return
                if path.startswith("/api/conversations/"):
                    try:
                        row_id = int(path.rsplit("/", 1)[-1])
                    except ValueError:
                        self.send_json(400, {"message": "invalid conversation"})
                        return
                    self.send_json(200, store.update_conversation(row_id, payload))
                    return
                if path.startswith("/api/knowledge/"):
                    try:
                        row_id = int(path.rsplit("/", 1)[-1])
                    except ValueError:
                        self.send_json(400, {"message": "invalid knowledge"})
                        return
                    self.send_json(200, store.update_knowledge(row_id, payload))
                    return
            except (ValueError, json.JSONDecodeError) as exc:
                self.send_json(400, {"message": str(exc)})
                return
            except Exception:
                self.send_json(500, {"message": "request failed"})
                return
            self.send_json(404, {"message": "not found"})

        def do_DELETE(self):
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            if not self.authorized():
                self.send_json(401, {"message": "login required"})
                return
            if path.startswith("/api/tools/"):
                name = path.rsplit("/", 1)[-1]
                try:
                    store.remove_model_tool(name)
                except ValueError as exc:
                    self.send_json(400, {"message": str(exc)})
                    return
                self.send_json(200, store.get_model_settings())
                return
            if path.startswith("/api/knowledge/"):
                try:
                    row_id = int(path.rsplit("/", 1)[-1])
                except ValueError:
                    self.send_json(400, {"message": "invalid knowledge"})
                    return
                try:
                    store.delete_knowledge(row_id)
                except ValueError as exc:
                    self.send_json(404, {"message": str(exc)})
                    return
                self.send_json(200, {"status": "deleted"})
                return
            if path.startswith("/api/conversations/"):
                try:
                    row_id = int(path.rsplit("/", 1)[-1])
                except ValueError:
                    self.send_json(400, {"message": "invalid conversation"})
                    return
                try:
                    store.delete_conversation(row_id)
                except ValueError as exc:
                    self.send_json(404, {"message": str(exc)})
                    return
                self.send_json(200, {"status": "deleted"})
                return
            self.send_json(404, {"message": "not found"})

    return Handler


def cleanup_loop(store, interval=60):
    while True:
        time.sleep(interval)
        try:
            deleted = store.enforce_retention()
            if deleted["total"]:
                print("retention deleted %s logs" % deleted["total"], flush=True)
        except Exception as exc:
            print("retention cleanup failed: %s" % exc, flush=True)


def serve(settings):
    store = Store(
        settings["db_path"],
        defaults=settings,
    )
    store.overlay_runtime(settings)
    if Path(settings["db_path"]) != Path(store.db_path):
        store = Store(settings["db_path"], defaults=settings)
        store.overlay_runtime(settings)
    store.ensure_default_account()
    sessions = SessionStore(settings)
    limiter = RateLimiter()
    ssh_sessions = SshSessionStore()
    thread = threading.Thread(target=cleanup_loop, args=(store,), daemon=True)
    thread.start()
    server = ThreadingHTTPServer((settings["host"], settings["port"]), make_handler(settings, store, sessions, limiter, ssh_sessions))
    print(
        "glasses memory listening on %s:%s db=%s" % (settings["host"], settings["port"], settings["db_path"]),
        flush=True,
    )
    server.serve_forever()


def systemd_env():
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/%s" % os.getuid())
    return env


def install_service(config_path):
    unit = Path.home() / ".config" / "systemd" / "user" / "glasses-memory.service"
    unit.parent.mkdir(parents=True, exist_ok=True)
    python = ROOT / "venv" / "bin" / "python"
    unit.write_text(
        "\n".join(
            [
                "[Unit]",
                "Description=Glasses conversation memory website",
                "After=basic.target",
                "",
                "[Service]",
                "Type=simple",
                "WorkingDirectory=%s" % ROOT,
                'ExecStart="%s" -u "%s" serve --config "%s"' % (python, ROOT / "log_server.py", config_path),
                "Restart=always",
                "RestartSec=5",
                "",
                "[Install]",
                "WantedBy=default.target",
                "",
            ]
        )
    )
    env = systemd_env()
    linger = subprocess.run(
        ["loginctl", "enable-linger", str(os.getuid())],
        env=env,
        check=False,
        text=True,
        capture_output=True,
    )
    subprocess.run(["systemctl", "--user", "daemon-reload"], env=env, check=True)
    subprocess.run(
        ["systemctl", "--user", "enable", "--now", "glasses-memory.service"],
        env=env,
        check=True,
    )
    if linger.returncode != 0:
        print("installed and started glasses-memory.service")
        print("could not enable linger; the website may wait until this user logs in after a reboot")
        if linger.stderr:
            print(linger.stderr.strip())
        return
    print("installed and started glasses-memory.service")
    print("the website will start automatically after a reboot")


def main():
    parser = argparse.ArgumentParser(description="Glasses memory website")
    parser.add_argument("command", nargs="?", default="serve", choices=("serve", "install"))
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args()
    settings = load_settings(args.config)
    if args.command == "install":
        install_service(Path(args.config).expanduser().resolve())
        return 0
    serve(settings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
