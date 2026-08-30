import EN_WORD_FREQUENCIES from '../data/enWordFrequencies.json';

// Conservative generic spelling correction for voice transcripts.
//
// A word is only replaced when the best dictionary candidate at edit distance
// 1 is a common English word and clearly outranks every alternative. Words
// already in the dictionary, proper nouns, acronyms, and identifiers are never
// touched, and no words are ever added or removed. Behaviour mirrors the
// backend `correct_query` service so the corrected text shown in the chat
// input matches what the RAG pipeline ultimately sees.

const WORD_FREQUENCY = EN_WORD_FREQUENCIES;
const LETTERS = 'abcdefghijklmnopqrstuvwxyz';
const TOKEN_RE = /[A-Za-z]+|[^A-Za-z]+/g;

// Frequency floors: candidate must be common enough to trust.
const CAPITAL_CANDIDATE_FLOOR = 150000;
const LOWER_CANDIDATE_FLOOR = 8000;
const SHORT_CANDIDATE_FLOOR = 5000000;

// The best candidate must outrank the runner-up by at least this factor.
const DOMINANCE_RATIO = 2.0;

const isLetter = (char) => /[A-Za-z]/.test(char);
const isUpper = (char) => isLetter(char) && char === char.toUpperCase();

const edits1 = (word) => {
  const splits = [];
  for (let i = 0; i <= word.length; i += 1) {
    splits.push([word.slice(0, i), word.slice(i)]);
  }
  const results = new Set();
  for (const [left, right] of splits) {
    if (right) {
      // Deletion.
      results.add(left + right.slice(1));
      // Transposition.
      if (right.length > 1) results.add(left + right[1] + right[0] + right.slice(2));
    }
    // Replacement and insertion.
    for (const letter of LETTERS) {
      if (right) results.add(left + letter + right.slice(1));
      results.add(left + letter + right);
    }
  }
  return results;
};

const known = (words) => [...words].filter((word) => word in WORD_FREQUENCY);

const restoreCase = (candidate, original) =>
  isUpper(original[0]) ? candidate[0].toUpperCase() + candidate.slice(1) : candidate;

const correctWord = (word, sentenceStart) => {
  if (word.length < 3) return word;
  if (!isLetter(word[0])) return word;
  if (word === word.toUpperCase()) {
    // Acronym or code identifier.
    return word;
  }
  if (!sentenceStart && isUpper(word[0])) {
    // Capitalized mid-sentence: almost certainly a name or entity.
    return word;
  }

  const lower = word.toLowerCase();
  if (lower in WORD_FREQUENCY) {
    // Already-correct text; never rewrite it.
    return word;
  }

  const candidates = known(edits1(lower));
  if (candidates.length === 0) return word;

  candidates.sort((a, b) => (WORD_FREQUENCY[b] || 0) - (WORD_FREQUENCY[a] || 0));
  const best = candidates[0];
  const bestFrequency = WORD_FREQUENCY[best] || 0;
  const secondFrequency = candidates.length > 1 ? WORD_FREQUENCY[candidates[1]] || 0 : 0;

  const floor = word.length === 3
    ? SHORT_CANDIDATE_FLOOR
    : sentenceStart && isUpper(word[0])
      ? CAPITAL_CANDIDATE_FLOOR
      : LOWER_CANDIDATE_FLOOR;

  if (bestFrequency < floor) return word;
  if (secondFrequency && bestFrequency < secondFrequency * DOMINANCE_RATIO) return word;

  return restoreCase(best, word);
};

export const correctQuery = (text) => {
  if (!text || !text.trim()) return text;

  let sentenceStart = true;
  const corrected = [];
  const tokens = text.match(TOKEN_RE) || [];

  for (const token of tokens) {
    if (isLetter(token[0])) {
      corrected.push(correctWord(token, sentenceStart));
      sentenceStart = false;
    } else {
      corrected.push(token);
      if (/[.!?]/.test(token)) sentenceStart = true;
    }
  }

  return corrected.join('');
};

export default correctQuery;
