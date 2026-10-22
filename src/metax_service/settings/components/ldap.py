from environs import env

LDAP_HOST = env.str("LDAP_HOST", "")
LDAP_PORT = env.int("LDAP_PORT", 636)
LDAP_BIND_DN = env.str("LDAP_BIND_DN", "")
LDAP_PASSWORD = env.str("LDAP_PASSWORD", "")
LDAP_SERVICE_CLASS = "apps.users.ldap.LdapIdm"
