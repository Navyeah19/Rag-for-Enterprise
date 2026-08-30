import { describe, it, expect } from 'vitest';
import { correctQuery } from '../spellCorrection';

describe('correctQuery', () => {
  it('corrects obvious spelling errors', () => {
    expect(correctQuery('What is teh leave policy?')).toBe('What is the leave policy?');
    expect(correctQuery('Whta is the meeting schedule?')).toBe('What is the meeting schedule?');
    expect(correctQuery('Please recieve the report')).toBe('Please receive the report');
  });

  it('leaves already-correct text unchanged', () => {
    const question = 'What is the company leave policy?';
    expect(correctQuery(question)).toBe(question);
  });

  it('corrects multiple spelling errors in one transcript', () => {
    expect(correctQuery('Whta are teh main benifits of the compnay?')).toBe(
      'What are the main benefits of the company?'
    );
  });

  it('corrects without changing the intended meaning', () => {
    const corrected = correctQuery('Qestion about teh employee handbook');
    expect(corrected).toBe('Question about the employee handbook');
    expect(corrected.toLowerCase()).toContain('question');
    expect(corrected.toLowerCase()).toContain('handbook');
  });

  it('leaves ambiguous misspellings alone to preserve meaning', () => {
    // "whre" could be "were" or "where"; guessing would change the meaning.
    expect(correctQuery('Whre is the meeting?')).toBe('Whre is the meeting?');
  });

  it('returns empty input unchanged', () => {
    expect(correctQuery('')).toBe('');
  });

  it('returns whitespace-only input unchanged', () => {
    expect(correctQuery('   ')).toBe('   ');
  });

  it('preserves case and punctuation', () => {
    expect(correctQuery('Whta is teh policy for remote work?')).toBe(
      'What is the policy for remote work?'
    );
  });

  it('does not rewrite proper nouns', () => {
    expect(correctQuery('What is Navya leave policy?')).toBe('What is Navya leave policy?');
    expect(correctQuery('Navya is the project lead')).toBe('Navya is the project lead');
    expect(correctQuery('Summarize the status of Acme onboarding')).toBe(
      'Summarize the status of Acme onboarding'
    );
  });

  it('does not rewrite acronyms, numbers, or identifiers', () => {
    expect(correctQuery('Tell me about the API and Q3')).toBe('Tell me about the API and Q3');
    expect(correctQuery('What is the policy in 2024?')).toBe('What is the policy in 2024?');
  });

  it('never adds or removes words', () => {
    const question = 'Whre did the team go';
    const corrected = correctQuery(question);
    expect(corrected.split(/\s+/)).toHaveLength(question.split(/\s+/).length);
  });

  it('never applies domain-specific replacements', () => {
    expect(correctQuery('What about Project Apollo?')).toBe('What about Project Apollo?');
    expect(correctQuery('Budget for Q4 is 42')).toBe('Budget for Q4 is 42');
  });
});
