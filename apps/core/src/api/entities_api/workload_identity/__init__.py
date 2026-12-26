"""How a Core container gets AWS credentials of its own (spec 019).

Nothing here runs unless a deployment turns workload identities on
(``apps/core/deploy/workload-identity``): without them the AWS SDKs look for credentials as
they always did, and a local or sovereign deployment needs no AWS at all.
"""
