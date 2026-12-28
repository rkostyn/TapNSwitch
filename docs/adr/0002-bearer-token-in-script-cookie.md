# The app sends its token as a bearer header, kept in a script-set cookie

The app stores a User's 7-day sign-in token in a cookie it sets from script, and it sends the token on every API call as `Authorization: Bearer …`. The browser never attaches that cookie to API requests by itself. This means the API has no cookie-authenticated routes for the app, so cross-site request forgery doesn't apply to them, and the app and API can stay on different origins (as in the stock deploy) with plain CORS. The cost is that a script flaw on the app's origin can read the token and use it elsewhere until it expires. To limit that, production sets the cookie's Secure flag and sends HSTS, a refresh revokes the token it replaces, and a User can sign out everywhere.

The admin panel uses an HttpOnly, SameSite=Strict cookie instead. That isn't a contradiction: the admin panel is server-rendered on the API's own origin, while the app is a separate single-page app calling the API cross-origin.

## Considered Options

- **Server-set HttpOnly cookie for the app**: a script flaw could no longer steal the token, though it could still act through the open page. But every API mutation would then need CSRF protection. The cross-origin stock deploy would also need `SameSite=None; Secure` cookies and credentialed CORS, which means HTTPS even locally, unless the app and API move onto one origin.

## Revisit when

The app and API move onto one origin, or the app starts rendering content from outside sources, which would make a script flaw more likely.
