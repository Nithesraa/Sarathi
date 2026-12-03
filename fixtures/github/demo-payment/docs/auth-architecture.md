# Authentication & Token Refresh Architecture

This document covers internal OAuth2 session refresh for the customer portal (`AUTH-201`). It does not govern merchant payment gateway releases.

- Access tokens expire after 15 minutes.
- Refresh tokens are rotated on every use and stored in HTTP-only cookies.
