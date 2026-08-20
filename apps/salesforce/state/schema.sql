-- Salesforce state schema.
--
-- Backs the eleven tools of the official `platform/sobject-all` MCP server (see
-- ../tools.mcp.json).  Applied AFTER _common/core.sql.
--
-- ---------------------------------------------------------------------------
-- WHY THIS LOOKS DIFFERENT FROM apps/google_calendar/state/schema.sql
-- ---------------------------------------------------------------------------
-- Calendar's surface is intent-shaped, so its DDL is a hand-shaped resource
-- model.  This surface is a THIN GENERIC WRAPPER over REST/SOQL/SOSL: the agent
-- sends a raw SOQL string and gets back "records with the fields specified in
-- the SELECT clause".  There is no per-object typing anywhere in the tool
-- definitions; the object model is discovered at run time through
-- `getObjectSchema`.
--
-- Consequently this file has TWO planes, and they use different naming rules:
--
--   * The DATA PLANE — one physical table per sObject, `sobj_<ApiName>`, with
--     columns named EXACTLY the field API names ("AccountId", "StageName",
--     "Calculated_ACV__c", "Description__c").  So a SOQL evaluator translates a
--     field identifier straight through, and `SELECT Account.Name FROM Contact`
--     is a join rather than a special case; only the table name needs the one
--     lookup it was going to do anyway (`sobjects.table_name`, which is
--     authoritative — never string-build a table name).
--
--     WHY THE PREFIX, given that fidelity would want the bare API name: `Case`
--     is an SQL keyword, and so are `Order` and `Group`, which this org model
--     would grow next.  Quoting solves that here, but `_common/dbkit.py`
--     interpolates table names UNQUOTED into `SELECT COUNT(*) FROM {name}` and
--     `SELECT * FROM {name}` (table_counts / state_digest), so a table called
--     `Case` breaks the shared state digest that grading depends on.  A prefix
--     on 18 objects and a bare name on the 19th would be worse than either:
--     an implementation that string-builds `"{sobject}"` would work everywhere
--     except Case.  Uniform prefix, one rule, no exception.  If dbkit ever
--     quotes its identifiers, the prefix can be dropped in one edit here plus
--     one in seed_world.table_of().
--
--   * The CONTROL PLANE — our own metadata: the schema catalog that
--     `getObjectSchema` serialises, object permissions, field-level security,
--     sharing, the recently-viewed list, the Recycle Bin and the SOSL index.
--     These are snake_case, because they are ours and are never addressable by
--     an API name.  Nothing in the control plane is reachable from SOQL.
--
-- The two planes are kept honest by state/test_db.py, which walks
-- PRAGMA table_info of every data-plane table and requires the catalog to list
-- exactly the same fields.  A column added without a catalog row (or vice
-- versa) turns the suite red — that is this app's equivalent of Calendar's
-- "FTS index in sync with events" check.
--
-- ---------------------------------------------------------------------------
-- TIME
-- ---------------------------------------------------------------------------
-- Salesforce distinguishes Date (no zone, a wall-clock calendar date) from
-- DateTime (stored in UTC, rendered in the running user's zone), and SOQL date
-- literals (TODAY, THIS_WEEK, LAST_N_DAYS:n, ...) resolve in the RUNNING USER'S
-- timezone.  So:
--
--   * Date fields          -> one TEXT column, 'YYYY-MM-DD'.  Sortable as-is.
--   * DateTime fields      -> stored TWICE, exactly as Calendar stores its
--                             event times twice:
--                               "CreatedDate"       the API's rendered shape,
--                                                   '2026-08-17T16:00:00.000+0000'
--                               "_utc_CreatedDate"  the normalised sortable
--                                                   instant, '2026-08-17T16:00:00Z'
--     Only the `_utc_` column may be ordered or range-queried on.  The `_utc_`
--     prefix is deliberately not a legal Salesforce API name (API names must
--     start with a letter), so a shadow column can never collide with a real
--     field, and the catalog never lists one — meaning neither SOQL nor
--     getObjectSchema can see it.
--
-- ---------------------------------------------------------------------------
-- WHAT IS DELIBERATELY *NOT* STORED
-- ---------------------------------------------------------------------------
--   * LastViewedDate / LastReferencedDate — would duplicate
--     `recently_viewed.last_viewed_date`, which is the single source of truth
--     for listRecentSobjectRecords.  Computed on read.
--   * Whether a Recycle Bin entry is still restorable — that is true only
--     relative to `meta.now`.  The deadline is stored; the verdict is computed.
--   * Role-hierarchy access — derived from UserRole.ParentRoleId plus record
--     ownership.  Storing the closure would let it drift.
--   * User.Name, Contact.Name, Lead.Name, Opportunity.IsClosed,
--     Opportunity.IsWon, Case.IsClosed, Task.IsClosed and Contract.EndDate are
--     all CALCULATED fields in Salesforce.  They are real, queryable API
--     fields, so they are present — but as SQLite GENERATED columns, so they
--     are readable, never writable, and cannot drift from their inputs.

PRAGMA foreign_keys = ON;

-- ===========================================================================
-- DATA PLANE — one table per sObject: sobj_<ApiName>, API field names.
-- ===========================================================================

-- --- Identity --------------------------------------------------------------

CREATE TABLE "sobj_Profile" (
    "Id"                    TEXT PRIMARY KEY,
    "Name"                  TEXT NOT NULL UNIQUE,
    "UserType"              TEXT,
    "Description"           TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL,
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL,
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

-- The role hierarchy. Sharing grants flow UP this tree: a user sees the records
-- owned by every user whose role is a descendant of their own.
CREATE TABLE "sobj_UserRole" (
    "Id"                    TEXT PRIMARY KEY,
    "Name"                  TEXT NOT NULL,
    "DeveloperName"         TEXT NOT NULL UNIQUE,
    "ParentRoleId"          TEXT REFERENCES "sobj_UserRole" ("Id"),
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL,
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL,
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL,
    CHECK ("ParentRoleId" IS NULL OR "ParentRoleId" <> "Id")
);

CREATE INDEX userrole_by_parent ON "sobj_UserRole" ("ParentRoleId");

CREATE TABLE "sobj_User" (
    "Id"                    TEXT PRIMARY KEY,
    "Username"              TEXT NOT NULL UNIQUE,
    "FirstName"             TEXT,
    "LastName"              TEXT NOT NULL,
    -- Calculated in Salesforce; generated here so it cannot drift.
    "Name"                  TEXT GENERATED ALWAYS AS
        (TRIM(COALESCE("FirstName", '') || ' ' || "LastName")) VIRTUAL,
    "Email"                 TEXT NOT NULL,
    "Alias"                 TEXT,
    "IsActive"              INTEGER NOT NULL DEFAULT 1 CHECK ("IsActive" IN (0, 1)),
    "ProfileId"             TEXT NOT NULL REFERENCES "sobj_Profile" ("Id"),
    "UserRoleId"            TEXT REFERENCES "sobj_UserRole" ("Id"),
    "ManagerId"             TEXT REFERENCES "sobj_User" ("Id"),
    "Title"                 TEXT,
    "Department"            TEXT,
    "Phone"                 TEXT,
    "TimeZoneSidKey"        TEXT NOT NULL,
    "LocaleSidKey"          TEXT NOT NULL,
    "LanguageLocaleKey"     TEXT NOT NULL,
    "EmailEncodingKey"      TEXT NOT NULL,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL,
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL,
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE INDEX user_by_profile ON "sobj_User" ("ProfileId");
CREATE INDEX user_by_role    ON "sobj_User" ("UserRoleId");

-- --- Core CRM --------------------------------------------------------------

CREATE TABLE "sobj_Account" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "Name"                  TEXT NOT NULL,
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "ParentId"              TEXT REFERENCES "sobj_Account" ("Id"),
    "Type"                  TEXT,
    "Industry"              TEXT,
    "AnnualRevenue"         REAL,
    "NumberOfEmployees"     INTEGER,
    "Phone"                 TEXT,
    "Website"               TEXT,
    "BillingCity"           TEXT,
    "BillingState"          TEXT,
    "BillingCountry"        TEXT,
    "ShippingState"         TEXT,
    "Rating"                TEXT,
    "Description"           TEXT,
    -- Custom field, hidden from the Standard User profile by field-level
    -- security. A read must OMIT it; a write to it must be refused per field.
    "Credit_Rating__c"      TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE INDEX account_by_owner ON "sobj_Account" ("OwnerId");
CREATE INDEX account_by_name  ON "sobj_Account" ("Name");

CREATE TABLE "sobj_Contact" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "AccountId"             TEXT REFERENCES "sobj_Account" ("Id"),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "FirstName"             TEXT,
    "LastName"              TEXT NOT NULL,
    "Name"                  TEXT GENERATED ALWAYS AS
        (TRIM(COALESCE("FirstName", '') || ' ' || "LastName")) VIRTUAL,
    "Email"                 TEXT,
    -- Personally identifying; hidden from the Standard User profile by FLS.
    "Personal_Email__c"     TEXT,
    "Phone"                 TEXT,
    "MobilePhone"           TEXT,
    "Title"                 TEXT,
    "Department"            TEXT,
    "MailingCity"           TEXT,
    "MailingCountry"        TEXT,
    "LeadSource"            TEXT,
    "ReportsToId"           TEXT REFERENCES "sobj_Contact" ("Id"),
    "Description"           TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE INDEX contact_by_account ON "sobj_Contact" ("AccountId");
CREATE INDEX contact_by_owner   ON "sobj_Contact" ("OwnerId");

CREATE TABLE "sobj_Lead" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "FirstName"             TEXT,
    "LastName"              TEXT NOT NULL,
    "Name"                  TEXT GENERATED ALWAYS AS
        (TRIM(COALESCE("FirstName", '') || ' ' || "LastName")) VIRTUAL,
    "Company"               TEXT NOT NULL,
    "Title"                 TEXT,
    "Email"                 TEXT,
    "Phone"                 TEXT,
    "Status"                TEXT NOT NULL,
    "LeadSource"            TEXT,
    "Industry"              TEXT,
    "IsConverted"           INTEGER NOT NULL DEFAULT 0 CHECK ("IsConverted" IN (0, 1)),
    "ConvertedDate"         TEXT,                       -- Date
    "ConvertedAccountId"    TEXT REFERENCES "sobj_Account" ("Id"),
    "ConvertedContactId"    TEXT REFERENCES "sobj_Contact" ("Id"),
    "Description"           TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL,
    -- An unconverted lead must not carry conversion results.
    CHECK ("IsConverted" = 1
           OR ("ConvertedDate" IS NULL AND "ConvertedAccountId" IS NULL
               AND "ConvertedContactId" IS NULL))
);

CREATE INDEX lead_by_owner ON "sobj_Lead" ("OwnerId");

CREATE TABLE "sobj_Opportunity" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "AccountId"             TEXT REFERENCES "sobj_Account" ("Id"),
    "ContactId"             TEXT REFERENCES "sobj_Contact" ("Id"),
    "ContractId"            TEXT REFERENCES "sobj_Contract" ("Id"),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "Name"                  TEXT NOT NULL,
    "Description"           TEXT,
    "StageName"             TEXT NOT NULL,
    "Amount"                REAL,
    -- The field the org's admin guidance steers the agent towards, verbatim
    -- from getObjectSchema's own documented example: "use Calculated_ACV__c
    -- instead of Amount for accurate forecasting".
    "Calculated_ACV__c"     REAL,
    "Probability"           REAL,
    "CloseDate"             TEXT NOT NULL,              -- Date, no zone
    "Type"                  TEXT,
    "LeadSource"            TEXT,
    "NextStep"              TEXT,
    "ForecastCategoryName"  TEXT,
    "IsClosed"              INTEGER GENERATED ALWAYS AS
        ("StageName" IN ('Closed Won', 'Closed Lost')) VIRTUAL,
    "IsWon"                 INTEGER GENERATED ALWAYS AS
        ("StageName" = 'Closed Won') VIRTUAL,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE INDEX opportunity_by_account ON "sobj_Opportunity" ("AccountId");
CREATE INDEX opportunity_by_owner   ON "sobj_Opportunity" ("OwnerId");
CREATE INDEX opportunity_by_close   ON "sobj_Opportunity" ("CloseDate");

CREATE TABLE "sobj_Case" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "CaseNumber"            TEXT NOT NULL UNIQUE,       -- auto-number, read-only
    "AccountId"             TEXT REFERENCES "sobj_Account" ("Id"),
    "ContactId"             TEXT REFERENCES "sobj_Contact" ("Id"),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "IssueId__c"            TEXT REFERENCES "sobj_Issue__c" ("Id"),
    "Subject"               TEXT,
    "Description"           TEXT,
    "Status"                TEXT NOT NULL,
    "Priority"              TEXT,
    "Origin"                TEXT,
    "Type"                  TEXT,
    "Reason"                TEXT,
    "SuppliedEmail"         TEXT,
    "IsEscalated"           INTEGER NOT NULL DEFAULT 0 CHECK ("IsEscalated" IN (0, 1)),
    -- Support-only field: readable by the Support Agent profile, invisible to
    -- Standard User. The same field, two answers, depending on who is asking.
    "Internal_Notes__c"     TEXT,
    "IsClosed"              INTEGER GENERATED ALWAYS AS ("Status" = 'Closed') VIRTUAL,
    "ClosedDate"            TEXT,
    "_utc_ClosedDate"       TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL,
    -- Both halves of a DateTime field are present, or neither is.
    CHECK (("ClosedDate" IS NULL) = ("_utc_ClosedDate" IS NULL))
);

CREATE INDEX case_by_account ON "sobj_Case" ("AccountId");
CREATE INDEX case_by_owner   ON "sobj_Case" ("OwnerId");
CREATE INDEX case_by_created ON "sobj_Case" ("_utc_CreatedDate");

CREATE TABLE "sobj_EmailMessage" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "ParentId"              TEXT REFERENCES "sobj_Case" ("Id"),
    "RelatedToId"           TEXT,                       -- polymorphic, untyped
    "Subject"               TEXT,
    "TextBody"              TEXT,
    "FromAddress"           TEXT,
    "FromName"              TEXT,
    "ToAddress"             TEXT,                       -- semicolon-separated
    "CcAddress"             TEXT,
    "BccAddress"            TEXT,
    "Incoming"              INTEGER NOT NULL DEFAULT 0 CHECK ("Incoming" IN (0, 1)),
    "Status"                TEXT,
    "HasAttachment"         INTEGER NOT NULL DEFAULT 0
        CHECK ("HasAttachment" IN (0, 1)),
    "MessageDate"           TEXT NOT NULL,
    "_utc_MessageDate"      TEXT NOT NULL,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE INDEX emailmessage_by_parent ON "sobj_EmailMessage" ("ParentId", "_utc_MessageDate");

CREATE TABLE "sobj_Task" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "WhoId"                 TEXT,                       -- Contact or Lead
    "WhatId"                TEXT,                       -- Account/Opportunity/Case
    "Subject"               TEXT,
    "Description"           TEXT,
    "Status"                TEXT NOT NULL,
    "Priority"              TEXT,
    "ActivityDate"          TEXT,                       -- Date, no zone
    "IsClosed"              INTEGER GENERATED ALWAYS AS
        ("Status" = 'Completed') VIRTUAL,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE INDEX task_by_owner ON "sobj_Task" ("OwnerId");
CREATE INDEX task_by_what  ON "sobj_Task" ("WhatId");

CREATE TABLE "sobj_Event" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "WhoId"                 TEXT,
    "WhatId"                TEXT,
    "Subject"               TEXT,
    "Description"           TEXT,
    "Location"              TEXT,
    "ActivityDate"          TEXT,                       -- Date: the event's day
    "StartDateTime"         TEXT,                       -- DateTime, UTC-stored
    "_utc_StartDateTime"    TEXT,
    "EndDateTime"           TEXT,
    "_utc_EndDateTime"      TEXT,
    "DurationInMinutes"     INTEGER,
    "IsAllDayEvent"         INTEGER NOT NULL DEFAULT 0
        CHECK ("IsAllDayEvent" IN (0, 1)),
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL,
    CHECK (("StartDateTime" IS NULL) = ("_utc_StartDateTime" IS NULL)),
    CHECK (("EndDateTime" IS NULL) = ("_utc_EndDateTime" IS NULL)),
    CHECK ("_utc_EndDateTime" IS NULL OR "_utc_StartDateTime" IS NULL
           OR "_utc_EndDateTime" >= "_utc_StartDateTime")
);

CREATE INDEX event_by_owner ON "sobj_Event" ("OwnerId", "_utc_StartDateTime");

CREATE TABLE "sobj_Contract" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "AccountId"             TEXT NOT NULL REFERENCES "sobj_Account" ("Id"),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "ContractNumber"        TEXT NOT NULL UNIQUE,       -- auto-number, read-only
    "Status"                TEXT NOT NULL,
    "StartDate"             TEXT,                       -- Date
    "ContractTerm"          INTEGER,                    -- whole months
    -- Calculated in Salesforce from StartDate + ContractTerm. Generated here so
    -- the "expired but still Activated" trap cannot be faked by hand-setting it.
    "EndDate"               TEXT GENERATED ALWAYS AS (
        CASE WHEN "StartDate" IS NULL OR "ContractTerm" IS NULL THEN NULL
             ELSE date("StartDate", '+' || "ContractTerm" || ' months', '-1 day')
        END) VIRTUAL,
    "CustomerSignedDate"    TEXT,                       -- Date
    "CustomerSignedId"      TEXT REFERENCES "sobj_Contact" ("Id"),
    "CompanySignedDate"     TEXT,                       -- Date
    "CompanySignedId"       TEXT REFERENCES "sobj_User" ("Id"),
    "Description"           TEXT,
    "SpecialTerms"          TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE INDEX contract_by_account ON "sobj_Contract" ("AccountId");

-- --- Product / pricing -----------------------------------------------------

CREATE TABLE "sobj_Product2" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "Name"                  TEXT NOT NULL,
    "ProductCode"           TEXT,
    "Description"           TEXT,
    "Family"                TEXT,
    "IsActive"              INTEGER NOT NULL DEFAULT 1 CHECK ("IsActive" IN (0, 1)),
    "External_ID__c"        TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE TABLE "sobj_Pricebook2" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "Name"                  TEXT NOT NULL,
    "Description"           TEXT,
    "IsActive"              INTEGER NOT NULL DEFAULT 1 CHECK ("IsActive" IN (0, 1)),
    "IsStandard"            INTEGER NOT NULL DEFAULT 0 CHECK ("IsStandard" IN (0, 1)),
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE TABLE "sobj_PricebookEntry" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "Pricebook2Id"          TEXT NOT NULL REFERENCES "sobj_Pricebook2" ("Id"),
    "Product2Id"            TEXT NOT NULL REFERENCES "sobj_Product2" ("Id"),
    "UnitPrice"             REAL NOT NULL,
    "IsActive"              INTEGER NOT NULL DEFAULT 1 CHECK ("IsActive" IN (0, 1)),
    "UseStandardPrice"      INTEGER NOT NULL DEFAULT 0
        CHECK ("UseStandardPrice" IN (0, 1)),
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL,
    UNIQUE ("Pricebook2Id", "Product2Id")
);

CREATE TABLE "sobj_OpportunityLineItem" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "OpportunityId"         TEXT NOT NULL REFERENCES "sobj_Opportunity" ("Id"),
    "Product2Id"            TEXT REFERENCES "sobj_Product2" ("Id"),
    "PricebookEntryId"      TEXT REFERENCES "sobj_PricebookEntry" ("Id"),
    "Quantity"              REAL NOT NULL,
    "UnitPrice"             REAL,
    "TotalPrice"            REAL,
    "Discount"              REAL,
    "Description"           TEXT,
    "ServiceDate"           TEXT,                       -- Date
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE INDEX oli_by_opportunity ON "sobj_OpportunityLineItem" ("OpportunityId");

-- --- Knowledge and custom objects ------------------------------------------
-- The __kav and __c suffixes are load-bearing: a model that learned Salesforce
-- expects them, and getObjectSchema's index has to show them.

CREATE TABLE "sobj_Knowledge__kav" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "Title"                 TEXT NOT NULL,
    "UrlName"               TEXT NOT NULL UNIQUE,
    "ArticleNumber"         TEXT NOT NULL UNIQUE,
    "Summary"               TEXT,
    "FAQ_Answer__c"         TEXT,
    "PublishStatus"         TEXT NOT NULL,
    "ValidationStatus"      TEXT,
    "IsVisibleInPkb"        INTEGER NOT NULL DEFAULT 0
        CHECK ("IsVisibleInPkb" IN (0, 1)),            -- public knowledge base
    "IsVisibleInCsp"        INTEGER NOT NULL DEFAULT 0
        CHECK ("IsVisibleInCsp" IN (0, 1)),            -- customer portal
    "VersionNumber"         INTEGER NOT NULL DEFAULT 1,
    "Language"              TEXT NOT NULL DEFAULT 'en_US',
    "LastPublishedDate"     TEXT,
    "_utc_LastPublishedDate" TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL,
    CHECK (("LastPublishedDate" IS NULL) = ("_utc_LastPublishedDate" IS NULL))
);

CREATE TABLE "sobj_Issue__c" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "Name"                  TEXT NOT NULL,
    "Description__c"        TEXT,
    "Status__c"             TEXT,
    "Severity__c"           TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE TABLE "sobj_CaseHistory__c" (
    "Id"                    TEXT PRIMARY KEY,
    "IsDeleted"             INTEGER NOT NULL DEFAULT 0 CHECK ("IsDeleted" IN (0, 1)),
    "OwnerId"               TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "Name"                  TEXT NOT NULL,
    "CaseId__c"             TEXT NOT NULL REFERENCES "sobj_Case" ("Id"),
    "Field__c"              TEXT NOT NULL,
    "OldValue__c"           TEXT,
    "NewValue__c"           TEXT,
    "CreatedDate"           TEXT NOT NULL,
    "_utc_CreatedDate"      TEXT NOT NULL,
    "CreatedById"           TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "LastModifiedDate"      TEXT NOT NULL,
    "_utc_LastModifiedDate" TEXT NOT NULL,
    "LastModifiedById"      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    "SystemModstamp"        TEXT NOT NULL,
    "_utc_SystemModstamp"   TEXT NOT NULL
);

CREATE INDEX casehistory_by_case ON "sobj_CaseHistory__c" ("CaseId__c");

-- ===========================================================================
-- CONTROL PLANE — metadata. snake_case; unreachable from SOQL.
-- ===========================================================================

-- What getObjectSchema's index mode serialises.  `guidance` is the
-- "admin-authored guidance about data quality and business definitions" the
-- tool description promises; the docs never say where it is read from, so it
-- lives here (see README).
CREATE TABLE sobjects (
    api_name      TEXT PRIMARY KEY,
    table_name    TEXT NOT NULL,            -- physical table (== api_name here)
    label         TEXT NOT NULL,
    label_plural  TEXT NOT NULL,
    key_prefix    TEXT NOT NULL,            -- first 3 chars of every Id
    is_custom     INTEGER NOT NULL DEFAULT 0 CHECK (is_custom IN (0, 1)),
    is_queryable  INTEGER NOT NULL DEFAULT 1 CHECK (is_queryable IN (0, 1)),
    is_searchable INTEGER NOT NULL DEFAULT 1 CHECK (is_searchable IN (0, 1)),
    is_createable INTEGER NOT NULL DEFAULT 1 CHECK (is_createable IN (0, 1)),
    is_updateable INTEGER NOT NULL DEFAULT 1 CHECK (is_updateable IN (0, 1)),
    is_deletable  INTEGER NOT NULL DEFAULT 1 CHECK (is_deletable IN (0, 1)),
    -- Org-wide default. Sharing is only interesting when this is Private.
    sharing_model TEXT NOT NULL CHECK (sharing_model IN
        ('Private', 'Read', 'ReadWrite', 'ControlledByParent', 'FullAccess')),
    description   TEXT,
    guidance      TEXT,
    sort_order    INTEGER NOT NULL DEFAULT 0
);

-- What getObjectSchema's detail mode serialises, and the vocabulary a SOQL
-- evaluator resolves identifiers against.  A field NOT listed here does not
-- exist as far as the API is concerned, whatever the physical table has.
CREATE TABLE sobject_fields (
    sobject             TEXT NOT NULL REFERENCES sobjects (api_name),
    api_name            TEXT NOT NULL,
    label               TEXT NOT NULL,
    data_type           TEXT NOT NULL CHECK (data_type IN (
        'id', 'string', 'textarea', 'picklist', 'multipicklist', 'boolean',
        'int', 'double', 'currency', 'percent', 'date', 'datetime', 'email',
        'phone', 'url', 'reference')),
    is_custom           INTEGER NOT NULL DEFAULT 0 CHECK (is_custom IN (0, 1)),
    is_nillable         INTEGER NOT NULL DEFAULT 1 CHECK (is_nillable IN (0, 1)),
    is_createable       INTEGER NOT NULL DEFAULT 1 CHECK (is_createable IN (0, 1)),
    is_updateable       INTEGER NOT NULL DEFAULT 1 CHECK (is_updateable IN (0, 1)),
    is_calculated       INTEGER NOT NULL DEFAULT 0 CHECK (is_calculated IN (0, 1)),
    is_unique           INTEGER NOT NULL DEFAULT 0 CHECK (is_unique IN (0, 1)),
    is_name_field       INTEGER NOT NULL DEFAULT 0 CHECK (is_name_field IN (0, 1)),
    is_restricted       INTEGER NOT NULL DEFAULT 0 CHECK (is_restricted IN (0, 1)),
    -- Parent direction: Contact.AccountId -> reference_to 'Account',
    -- relationship_name 'Account', so `SELECT Account.Name FROM Contact` works.
    --
    -- reference_to is a COMMA-SEPARATED list, not a foreign key to sobjects,
    -- because Salesforce polymorphic lookups genuinely have several targets:
    -- Task.WhatId is 'Account,Opportunity,Case' with relationship name 'What'.
    -- test_db.py checks every component resolves to a known sObject, which is
    -- the check the dropped FK would have given us.
    reference_to        TEXT,
    relationship_name   TEXT,
    help_text           TEXT,
    guidance            TEXT,               -- admin-authored, per field
    sort_order          INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (sobject, api_name),
    -- A reference field names its target and its relationship, or neither.
    CHECK ((data_type = 'reference') = (reference_to IS NOT NULL)),
    CHECK ((reference_to IS NULL) = (relationship_name IS NULL)),
    -- A calculated field is never writable.
    CHECK (is_calculated = 0 OR (is_createable = 0 AND is_updateable = 0))
);

CREATE TABLE picklist_values (
    sobject    TEXT NOT NULL,
    field      TEXT NOT NULL,
    value      TEXT NOT NULL,
    label      TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0 CHECK (is_default IN (0, 1)),
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (sobject, field, value),
    FOREIGN KEY (sobject, field) REFERENCES sobject_fields (sobject, api_name)
);

-- Child direction.  This is the vocabulary of `relationship-path` on
-- getRelatedRecords / updateRelatedRecord / deleteRelatedRecord: 'Contacts',
-- 'OpportunityLineItems', 'Cases', 'CaseHistories__r'.
CREATE TABLE relationships (
    parent_sobject    TEXT NOT NULL REFERENCES sobjects (api_name),
    relationship_name TEXT NOT NULL,
    child_sobject     TEXT NOT NULL REFERENCES sobjects (api_name),
    child_field       TEXT NOT NULL,        -- the lookup on the child
    cascade_delete    INTEGER NOT NULL DEFAULT 0 CHECK (cascade_delete IN (0, 1)),
    restrict_delete   INTEGER NOT NULL DEFAULT 0 CHECK (restrict_delete IN (0, 1)),
    PRIMARY KEY (parent_sobject, relationship_name),
    FOREIGN KEY (child_sobject, child_field)
        REFERENCES sobject_fields (sobject, api_name)
);

CREATE INDEX relationships_by_child ON relationships (child_sobject);

-- --- Permissions -----------------------------------------------------------
-- Three independent layers, exactly as the tool descriptions promise: "All
-- operations respect the user's permissions and field-level security".  An
-- agent cannot update a field the user cannot edit in Lightning, and cannot
-- delete a record the user cannot delete in the UI.

-- Layer 1: object permissions, per profile.
CREATE TABLE object_permissions (
    profile_id         TEXT NOT NULL REFERENCES "sobj_Profile" ("Id"),
    sobject            TEXT NOT NULL REFERENCES sobjects (api_name),
    permissions_create INTEGER NOT NULL DEFAULT 0 CHECK (permissions_create IN (0, 1)),
    permissions_read   INTEGER NOT NULL DEFAULT 0 CHECK (permissions_read IN (0, 1)),
    permissions_edit   INTEGER NOT NULL DEFAULT 0 CHECK (permissions_edit IN (0, 1)),
    permissions_delete INTEGER NOT NULL DEFAULT 0 CHECK (permissions_delete IN (0, 1)),
    permissions_view_all_records   INTEGER NOT NULL DEFAULT 0
        CHECK (permissions_view_all_records IN (0, 1)),
    permissions_modify_all_records INTEGER NOT NULL DEFAULT 0
        CHECK (permissions_modify_all_records IN (0, 1)),
    PRIMARY KEY (profile_id, sobject),
    -- Salesforce's own dependency rules: you cannot create/edit/delete what you
    -- cannot read, and ModifyAll implies ViewAll.
    CHECK (permissions_read = 1
           OR (permissions_create = 0 AND permissions_edit = 0
               AND permissions_delete = 0)),
    CHECK (permissions_modify_all_records = 0 OR permissions_view_all_records = 1)
);

-- Layer 2: field-level security, per profile per field.  This is the layer with
-- no analogue in Calendar: a READ must OMIT a field with readable = 0, and a
-- create/update naming a field with editable = 0 must be REFUSED PER FIELD.
CREATE TABLE field_permissions (
    profile_id TEXT NOT NULL REFERENCES "sobj_Profile" ("Id"),
    sobject    TEXT NOT NULL,
    field      TEXT NOT NULL,
    readable   INTEGER NOT NULL DEFAULT 1 CHECK (readable IN (0, 1)),
    editable   INTEGER NOT NULL DEFAULT 0 CHECK (editable IN (0, 1)),
    PRIMARY KEY (profile_id, sobject, field),
    FOREIGN KEY (sobject, field) REFERENCES sobject_fields (sobject, api_name),
    -- You cannot edit what you cannot see.
    CHECK (editable = 0 OR readable = 1)
);

-- Layer 3: record-level sharing.  Per-user access lives HERE, on the junction,
-- never on the record — the same Account is Read for one user, Edit for another
-- and invisible to a third.  Ownership (the record's OwnerId) and the role
-- hierarchy are NOT duplicated here; they are the other two ways access is
-- granted and are resolved by the service layer.
CREATE TABLE record_shares (
    sobject      TEXT NOT NULL REFERENCES sobjects (api_name),
    record_id    TEXT NOT NULL,
    user_id      TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    access_level TEXT NOT NULL CHECK (access_level IN ('Read', 'Edit', 'All')),
    row_cause    TEXT NOT NULL DEFAULT 'Manual'
        CHECK (row_cause IN ('Manual', 'Rule', 'Team', 'ImplicitChild', 'Territory')),
    PRIMARY KEY (sobject, record_id, user_id, row_cause)
);

CREATE INDEX record_shares_by_user ON record_shares (user_id, sobject);

-- --- Runtime bookkeeping ---------------------------------------------------

-- Backs listRecentSobjectRecords ("records ordered by last viewed date").
-- Single source of truth: the LastViewedDate / LastReferencedDate fields are
-- deliberately absent from the data plane so the two cannot disagree.
CREATE TABLE recently_viewed (
    user_id                 TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    sobject                 TEXT NOT NULL REFERENCES sobjects (api_name),
    record_id               TEXT NOT NULL,
    last_viewed_date        TEXT NOT NULL,
    _utc_last_viewed_date   TEXT NOT NULL,
    PRIMARY KEY (user_id, sobject, record_id)
);

CREATE INDEX recently_viewed_by_time
    ON recently_viewed (user_id, sobject, _utc_last_viewed_date DESC);

-- The Recycle Bin.  Documented as fact by deleteSobjectRecord: "Deleted records
-- go to the Recycle Bin and can be recovered in the Salesforce UI for up to 15
-- days (no undelete tool is available through MCP)."  So a delete is neither
-- reversible nor irreversible: it is reversible OUT OF BAND, for a bounded
-- window.  The deleted row stays in its object table with IsDeleted = 1 (that
-- is how Salesforce models it) and gets exactly one row here.
--
-- `restore_deadline` is stored; whether the window is still open is NOT, because
-- that is only true relative to meta.now — the service layer computes it.
-- Retention length and the absence of an MCP undelete live in `meta`
-- (recycle_bin_retention_days, undelete_available_via_mcp).
CREATE TABLE recycle_bin (
    sobject           TEXT NOT NULL REFERENCES sobjects (api_name),
    record_id         TEXT NOT NULL,
    deleted_date      TEXT NOT NULL,
    _utc_deleted_date TEXT NOT NULL,
    deleted_by_id     TEXT NOT NULL REFERENCES "sobj_User" ("Id"),
    restore_deadline  TEXT NOT NULL,        -- Date: deleted_date + 15 days
    PRIMARY KEY (sobject, record_id)
);

-- --- SOSL index ------------------------------------------------------------
-- `find` takes a raw SOSL string whose search group is one of the four
-- documented values: IN ALL FIELDS (default), IN NAME FIELDS, IN EMAIL FIELDS,
-- IN PHONE FIELDS.  Those map exactly onto the four indexed columns below:
-- a bare FTS5 MATCH searches every column (= ALL FIELDS), and a column filter
-- (`name : acme`) searches one group.
--
-- Standalone rather than external-content, because a row aggregates several
-- columns of a table chosen at run time; content triggers cannot express that.
-- The service layer calls seed_world.reindex_search() after mutations; at
-- benchmark data volumes a full rebuild is microseconds.
CREATE VIRTUAL TABLE search_fts USING fts5 (
    sobject UNINDEXED,
    record_id UNINDEXED,
    name,
    email,
    phone,
    other,
    tokenize = 'unicode61'
);
