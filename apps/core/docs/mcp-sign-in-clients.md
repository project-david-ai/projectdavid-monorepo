# Clients for the sign-in to MCP servers

Owners sign in, in their browser, to MCP servers that act for a person ([MCP.md](../MCP.md), section 31). The service
where they sign in has to know who asks: it knows a *client*. Many services register one by themselves, and there is
nothing to do. Others, Google among them, want the operator of a deployment to make one and to answer for it. This guide
says how, and how Core learns of it. The requirements are FR-024 of
[spec 009](../../../specs/009-tool-integration/spec.md), the rules are INV-TOL-21 to INV-TOL-23.

## The file

`MCP_SIGN_IN_CLIENTS_FILE` names a JSON file with a list of clients:

```json
[
  {
    "issuer": "https://accounts.google.com",
    "client_id": "1234567890-abc.apps.googleusercontent.com",
    "client_secret": "the client's secret",
    "redirect_uris": ["https://portal.example/mcp/sign-in/return"],
    "servers": {
      "https://gmailmcp.googleapis.com/mcp/v1self": [
        "https://www.googleapis.com/auth/gmail.readonly",
        "https://www.googleapis.com/auth/gmail.compose"
      ],
      "https://drivemcp.googleapis.com/mcp/v1self": [
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/drive.file"
      ],
      "https://calendarmcp.googleapis.com/mcp/v1self": [
        "https://www.googleapis.com/auth/calendar.readonly",
        "https://www.googleapis.com/auth/calendar.events"
      ]
    }
  }
]
```

| Entry | Meaning |
|---|---|
| `issuer` | the service, as it names itself in the document at `<issuer>/.well-known/oauth-authorization-server` |
| `client_id`, `client_secret` | what the service gave you; no `client_secret` for a client without one |
| `redirect_uris` | the pages to which a browser may come back, each written exactly as at the service |
| `servers` | the MCP servers that the client is used for, each with the rights that an owner may be asked for |

Core uses the client for these servers alone. Any owner can register any server, and any server can name Google as its
service: a token that Google makes for your client opens the owner's account whoever sends it, so no other server may
get one. Which of the rights an owner is asked for is up to the page that starts the sign-in; without a choice it is
all of them.

The file holds a secret. Keep it out of the image, the repository and `.env`, readable by its owner alone, and mount it
read-only into the `api` service and no other, for example in a compose override file:

```yaml
services:
  api:
    volumes:
      - /etc/projectdavid/mcp-sign-in:/run/secrets/mcp-sign-in:ro
```

Core reads the file again at every use. A file that cannot be read, or that is not in this form, is an error in the
API's log, and counts as no client: nobody can sign in with it, and nobody is signed out. A new secret for the same
client counts from the next use. With another `client_id` every owner has to sign in again.

## Google: Gmail, Drive and Calendar

Google's own guide is [Configure the Google Workspace MCP servers](https://developers.google.com/workspace/guides/configure-mcp-servers).

1. In a Google Cloud project turn on the APIs of the servers that you want to offer: the Gmail API and the Gmail MCP API,
   and the same two for Google Drive and for Google Calendar.
2. Fill in the consent screen: the name and the home page that owners will see, your privacy policy, and the rights from
   the file above ("Manually add scopes").
3. Make an OAuth client of the type web application, for an AI-powered agent, and add the address of the page to which
   the browser comes back. With the portal it is `https://<the portal's host>/mcp/sign-in/return`.
4. Write the client's id and secret into the file, set `MCP_SIGN_IN_CLIENTS_FILE` and start the `api` service again.
   `GET /v1/mcp/sign-in` then lists the servers.

**What Google asks the person first.** Each of the three servers has two addresses. At `/mcp/v1` it has all of its tools,
and [asks the person](https://developers.google.com/workspace/guides/mcp-elicitation) before some of them act, in a form
that the client has to show. An agent's Run has nobody to show it to, and Core says so to every server. `/mcp/v1self` is
Google's address for such clients: the tools that always ask are not there. On 2027-01-01 these were, among others, the
ones that send, answer and forward a mail, share a file and delete an event. Google can want an approval for other calls
too, such as putting something into the trash, changing a shared file or inviting a guest. Such a call does nothing, and
the agent reads that the person has to do it. An agent can therefore read mails and write drafts, and the person sends
them.

**What Google asks before everybody can use it.** An app whose consent screen is in the state "Testing" serves only the
test users that you list, a hundred at most, and each of their sign-ins ends after seven days. For everybody else Google
has to verify the app first. Reading mails, writing drafts and reading files are among the rights that Google calls
[restricted](https://support.google.com/cloud/answer/13464325): an app that keeps or passes on such data on a server also
needs a [security assessment](https://support.google.com/cloud/answer/13465431) by an independent assessor, again every
twelve months. Google's rules for such data, the
[limited use](https://developers.google.com/terms/api-services-user-data-policy) of it above all, then bind the
deployment. An app that is internal to one Google Workspace organisation needs neither.

**What a sign-in at Google is.** Owners choose the rights on Google's page one by one and can leave some out.
Google ends, with one sign-in, every other that the same account gave to the same client; so where an owner signs out of
Gmail and is still signed in to Drive, Core forgets the one and leaves it standing at Google until the owner signs out of
the other. Owners see and end it all at https://myaccount.google.com/connections.
