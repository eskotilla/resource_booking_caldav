To install this module, you need to:

- Install this module; its dependencies are installed automatically.
- Have an external CalDAV server (e.g. Radicale) reachable by Odoo and
  by the calendar clients. Deploying that server is out of the scope of
  this module.
- Put the CalDAV server behind a reverse proxy that authenticates
  clients against this module's `/caldav_auth` endpoint (nginx
  `auth_request`) and hands the authenticated login to the server in the
  `X-Remote-User` header (Radicale `http_x_remote_user` backend). The
  synchronization engine talks to the CalDAV server directly as the
  service account and does not need the proxy.
