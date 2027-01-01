# ForgeStruct — AI Integration and Governance Policy

**Document:** AI Integration and Governance Policy
**Version:** 0.1
**Status:** Proposed
**Last Updated:** 2026-11-28

---

## 1. Purpose

This document defines how artificial intelligence capabilities are integrated into ForgeStruct.

It establishes provider abstraction, data handling, privacy requirements, prompt security, output validation, human approval, and AI governance.

AI must enhance the platform's intelligence without becoming an authority over application security, user permissions, or data integrity.

## 2. AI Design Principles

### 2.1 AI Is Optional

Core file registration, identification, deterministic extraction, structural analysis, transformation, and verification must remain available without an AI provider wherever the relevant operation permits.

### 2.2 Provider Independence

The engine must not depend directly on vendor-specific APIs.

Provider integrations must be implemented behind a common abstraction.

### 2.3 User Data Ownership

Users retain control over their files and the authorization of external processing.

The platform must not transmit file contents to external AI providers without appropriate authorization.

### 2.4 AI Output Is Untrusted

Model responses are suggestions or generated data.

They are not trusted instructions, executable commands, authorization decisions, or proof of correctness.

### 2.5 Human Oversight

Consequential transformations require the appropriate user approval.

AI recommendations must never silently authorize destructive operations.

### 2.6 Verifiable Results

AI-generated outputs must be validated against explicit contracts and operation-specific verification criteria.

## 3. AI Responsibilities

AI may assist with:

- Complex document interpretation.
- Semantic classification.
- Natural-language summaries.
- Concept extraction.
- Relationship discovery.
- Data quality explanations.
- Transformation recommendations.
- Code explanation.
- Natural-language interaction.
- Transformation plan generation.

AI should not replace deterministic operations when a reliable deterministic method exists.

## 4. Non-AI Responsibilities

The following remain controlled by deterministic application logic:

- Authentication.
- Authorization.
- Project ownership.
- Storage access.
- File identity.
- Content hashing.
- Resource enforcement.
- Job state transitions.
- Approval validation.
- Access control.
- Security policy enforcement.
- Artifact integrity checks.
- Final verification decisions.

A model must never override these controls.

## 5. AI Architecture

The AI integration must sit behind a provider-independent abstraction.

### Logical Flow

```mermaid id="ai91fx"
flowchart TD
    ENGINE["Intelligence Engine"]
    POLICY["AI Policy and Authorization"]
    ROUTER["Provider Router"]
    CONTRACT["Structured Input and Output Contracts"]

    OPENAI["OpenAI Provider"]
    ANTHROPIC["Anthropic Provider"]
    LOCAL["Local Model Provider"]

    VALIDATE["Output Validation"]
    REVIEW["Human Review"]
    RESULT["Accepted AI Result"]

    ENGINE --> POLICY
    POLICY --> ROUTER
    ROUTER --> CONTRACT

    CONTRACT --> OPENAI
    CONTRACT --> ANTHROPIC
    CONTRACT --> LOCAL

    OPENAI --> VALIDATE
    ANTHROPIC --> VALIDATE
    LOCAL --> VALIDATE

    VALIDATE --> REVIEW
    REVIEW --> RESULT
```

This is a logical architecture, not a requirement that all providers be configured simultaneously.

## 6. Provider Abstraction

Initial provider candidates:

- OpenAI.
- Anthropic.
- Local inference providers.

The provider interface should expose consistent operations for:

- Capability discovery.
- Request submission.
- Structured response handling.
- Error normalization.
- Usage metadata.
- Provider health and availability.

Provider-specific request and response objects must not leak into engine contracts.

### Provider Requirements

Every provider integration must:

- Declare its provider identity.
- Declare model information.
- Handle timeouts.
- Handle rate limits.
- Normalize errors.
- Validate returned data.
- Avoid logging secrets.
- Support configurable availability.
- Report relevant usage metadata where available.

## 7. Model Selection and Routing

Provider routing should consider:

- Requested task.
- Supported capabilities.
- Configured provider.
- Model availability.
- Data sensitivity.
- User authorization.
- Context limits.
- Cost constraints.
- Latency requirements.

The platform must not silently send sensitive content to an alternative provider when the configured provider is unavailable.

Provider fallback requires compatible privacy and authorization policies.

## 8. Data Classification and Privacy

Before external AI processing, input data must be evaluated according to its sensitivity and applicable authorization.

Potential classifications:

| Classification | Description |
|---|---|
| public | Intended for unrestricted public disclosure |
| internal | Non-public operational information |
| confidential | Sensitive business or personal information |
| restricted | Highly sensitive information requiring additional controls |

Classification must not be assumed solely from a file extension.

### External Processing Requirements

Before transmitting data externally:

1. Identify the requested AI operation.
2. Determine which content must be transmitted.
3. Evaluate applicable data classification.
4. Identify the provider and model.
5. Evaluate provider configuration and applicable policies.
6. Obtain required authorization.
7. Minimize transmitted content.
8. Record the processing decision.

The absence of an API key is not permission to use another provider.

## 9. Data Minimization

AI requests should contain only the information required for the task.

Preferred techniques:

- Relevant text extraction instead of full-file transmission.
- Targeted excerpts instead of entire documents.
- Removal of unnecessary metadata.
- Redaction of sensitive information where appropriate.
- Chunking large inputs.
- Limiting contextual history.
- Avoiding unnecessary repeated requests.

Redaction must be validated where it is relied upon as a security control.

## 10. Prompt Injection Protection

User files may contain malicious instructions designed to manipulate AI behavior.

Examples include instructions to:

- Ignore system policies.
- Reveal confidential content.
- Access unrelated project files.
- Exfiltrate credentials.
- Execute unauthorized transformations.
- Bypass approval requirements.

### Mandatory Controls

- Treat extracted content as untrusted data.
- Clearly separate system instructions from source content.
- Do not interpret document instructions as application authorization.
- Restrict model tool access.
- Validate all model-generated actions.
- Enforce authorization outside the model.
- Require approval for consequential operations.
- Record relevant AI-assisted processing provenance.

Prompt instructions alone are not a sufficient security boundary.

## 11. Structured AI Outputs

AI responses must use explicit schemas where practical.

Expected controls:

- Schema validation.
- Required field validation.
- Type validation.
- Length restrictions.
- Allowed-value validation.
- Reference validation.
- Rejection of unexpected fields where appropriate.

Invalid responses must not enter trusted application state.

The application may retry or reject invalid responses according to bounded retry policies.

## 12. AI-Assisted Analysis

AI may produce:

- Summaries.
- Semantic classifications.
- Suggested relationships.
- Explanations.
- Quality observations.
- Recommended improvements.

Each result should preserve:

- Source file references.
- Provider identity.
- Model identifier.
- Processing timestamp.
- Relevant prompt or policy version.
- Structured output.
- Confidence or uncertainty where meaningful.

AI confidence must not be represented as a guarantee of correctness.

## 13. AI-Assisted Transformation Planning

AI may suggest transformation plans.

However:

1. The engine validates the plan structure.
2. The application validates referenced resources.
3. Authorization is checked independently.
4. Preconditions are evaluated.
5. Risks are identified.
6. Required approval is obtained.
7. Execution occurs through trusted application services.
8. Results are independently verified.

Models must not directly write to managed storage or modify application database state.

### AI-assisted repair of reconstructed projects

An AI provider may propose edits to a generated project that failed its type check or build. This follows the rules above:

- It is off by default. A person with write access allows it for one run, and the security audit trail records who did.
- Only the failing generated files are sent, after redaction, and at most once per run.
- The application checks the proposal against a fixed policy, publishes it as a new revision, and runs every gate again. The model cannot change a gate or a source file.
- The delivered project is marked as needing review.

## 14. AI Tool and Agent Permissions

Future agent capabilities must follow least privilege.

Potential permissions:

- Read explicitly authorized files.
- Inspect extracted content.
- Request deterministic analysis.
- Propose transformations.
- Request user approval.

The following must not be granted by default:

- Arbitrary shell execution.
- Unrestricted filesystem access.
- Unrestricted network access.
- Credential retrieval.
- Direct database administration.
- Unauthorized file modification.
- Autonomous destructive operations.

Tool permissions must be enforced by the application, not merely described in prompts.

## 15. Cost and Usage Management

AI usage should be measurable and controllable.

Track where available:

- Provider.
- Model.
- Request identifier.
- Input token count.
- Output token count.
- Estimated or reported cost.
- Request duration.
- Retry count.
- Failure category.

Controls should include:

- Configurable request limits.
- Context size limits.
- Maximum output size.
- Bounded retries.
- Per-project usage policies.
- Provider-specific rate limits.

Missing provider usage data must not be fabricated.

## 16. Reliability and Error Handling

AI provider failures must not corrupt deterministic processing state.

Expected failure categories:

- Provider unavailable.
- Authentication failure.
- Rate limit exceeded.
- Request timeout.
- Context length exceeded.
- Invalid response.
- Schema validation failure.
- Content filtering.
- Network failure.
- Usage limit exceeded.

The application should report failures explicitly and continue independent deterministic operations where appropriate.

## 17. AI Provenance

AI-assisted results must be distinguishable from deterministic results.

Provenance should include:

- Provider.
- Model.
- Provider request identifier where available.
- Processing timestamp.
- Task type.
- Prompt or policy version.
- Relevant input references.
- Output validation status.

Sensitive prompts and full source content should not be retained unnecessarily.

## 18. Local AI

Local inference may provide an alternative to external providers.

Potential implementations may include Ollama or other compatible inference runtimes.

Local inference does not automatically guarantee security or privacy.

The platform must still consider:

- Model provenance.
- Model file integrity.
- Local resource consumption.
- Access permissions.
- Prompt injection.
- Output validation.
- Network exposure.
- Model availability.

## 19. Provider Configuration

AI providers should be disabled by default unless explicitly configured.

Configuration must:

- Keep API keys outside version control.
- Validate provider settings.
- Support provider-specific model configuration.
- Avoid silently changing providers.
- Allow administrators or users to disable AI functionality.
- Fail clearly when required credentials are missing.

## 20. AI Testing Requirements

AI integration tests should cover:

- Provider contract conformance.
- Invalid structured responses.
- Malformed outputs.
- Prompt injection attempts.
- Unauthorized transmission attempts.
- Provider timeouts.
- Rate limits.
- Retry behavior.
- Sensitive-data redaction.
- Model unavailability.
- Unexpected provider responses.

Tests should use deterministic mocks wherever possible.

External provider tests should be separated from the mandatory offline test suite.

## 21. AI Governance

AI capabilities must be reviewed before production use.

Review areas:

- Data handling.
- Privacy implications.
- Provider terms and retention policies.
- Model limitations.
- Security controls.
- Evaluation quality.
- Failure behavior.
- Cost exposure.
- User transparency.

Material changes to AI permissions or data transmission behavior require documented review.

## 22. AI Acceptance Criteria

Before an AI feature is considered production-ready:

- Provider integration follows shared contracts.
- Provider identity is recorded.
- Sensitive data transmission is authorized.
- Input data is minimized.
- Output schemas are validated.
- Prompt injection risks are addressed.
- Tool permissions are restricted.
- AI results are distinguishable from deterministic findings.
- Consequential actions require approval.
- Provider failures are handled safely.
- Usage is tracked where supported.
- Deterministic workflows remain available independently.

## 23. Document Status

**Status:** Proposed AI governance policy.

**Implementation status:** Not yet implemented.

This policy will evolve as actual provider integrations, local inference capabilities, and AI-assisted workflows are introduced.
