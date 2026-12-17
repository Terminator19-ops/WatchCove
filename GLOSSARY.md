# WatchCove

Shared language for WatchCove accounts, private media libraries, and future social features.

## Identity and accounts

**User**:
A person with a WatchCove **Account** who owns a private **Media library**.
_Avoid_: account, customer, profile (when referring to the person)

**Account**:
The identity and lifecycle record through which a **User** accesses WatchCove.
_Avoid_: user (when referring to the record rather than the person)

**User ID**:
The immutable unique identity of an **Account**, independent of its changeable **Username**.
_Avoid_: username ID, handle ID

**Username**:
A globally unique public handle for finding and recognizing a **User**; it may change without changing the **User ID**.
_Avoid_: display name (when referring to the public handle), login name

**Account status**:
The lifecycle state of an **Account**: `active`, `inactive` (a future inactivity classification), or `pending_deletion` (recoverable during the deletion grace period).
_Avoid_: account state, deletion flag

**Pending deletion**:
The recoverable state entered after an account-deletion request and lasting 30 days before permanent cleanup.
_Avoid_: deleted, disabled

## Authentication

**Session**:
One authenticated sign-in for one device or browser, revocable independently from other sessions.
_Avoid_: login token, credential

**Plan**:
The account policy tier that determines limits such as active-session count, session lifetimes, and storage quota.
_Avoid_: role (unless authorization is meant), subscription (unless billing is meant)

**Free plan**:
The V1 default **Plan**, limited to one active **Session**, a five-minute idle timeout, and a ten-minute absolute session lifetime.

**Pro plan**:
A future **Plan** whose session and quota policies may allow multiple active sessions and larger limits.

## Media and storage

**Media**:
A video owned by one **User** and represented by metadata plus stored video bytes.
_Avoid_: video record (when referring to the domain concept), file (when referring to the metadata)

**Media library**:
The private collection of **Media** owned by one **User**.
_Avoid_: videos page, gallery

**Original filename**:
The filename supplied with an upload, retained as immutable source metadata.
_Avoid_: title, display name

**Title**:
The user-facing name of **Media**, independent from its **Original filename** and changeable by its owner.
_Avoid_: filename (when referring to the editable name)

**Storage quota**:
The maximum number of bytes a **User** may occupy with retained **Media** under their **Plan**.
_Avoid_: upload limit (when referring to total retained storage)

**Viewing allowance**:
The time an **Account** may spend watching **Media** across solo playback and **Rooms** in a rolling seven-day window. Pauses and buffering do not count.

## Watch parties

**Room**:
A shared viewing space where participants follow one playback timeline for the selected **Media**.

**Playback drift**:
The difference between a participant's playback position and the expected position on the **Room** timeline.

**Host**:
The one **User** who selects **Media** and controls shared playback in a **Room**.

**Viewer**:
A participant who follows the **Host** in a **Room**. Watching there grants no ownership or access to the owner's **Media library**.

**Room block**:
A restriction that prevents a **User** from requesting entry again for the lifetime of a particular **Room**.
