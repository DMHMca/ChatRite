import sys, numpy as np
import os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'dictate'))
import dictate as d
ok = 0; bad = 0
def check(name, cond, extra=''):
    global ok, bad
    if cond: ok += 1
    else: bad += 1
    print(('PASS ' if cond else 'FAIL ') + name, '' if cond else extra)

# --- endpointer with synthetic audio
rng = np.random.default_rng(1)
def noise(sec, a=0.002): return (rng.standard_normal(int(sec*d.RATE))*a).astype('float32')
def voice(sec, a=0.08):
    t = np.arange(int(sec*d.RATE))/d.RATE
    return (a*np.sin(2*np.pi*180*t)*(0.6+0.4*np.sin(2*np.pi*3*t)) + rng.standard_normal(len(t))*0.004).astype('float32')
stream = np.concatenate([noise(1.0), voice(1.5), noise(1.2), voice(0.1), noise(1.2), voice(2.0), noise(1.5)])
ep = d.Endpointer()
utts = []
for i in range(0, len(stream) - d.BLOCK, d.BLOCK):
    utts += ep.feed(stream[i:i+d.BLOCK])
check('two phrases found, click ignored', len(utts) == 2, len(utts))
if len(utts) == 2:
    check('first phrase about 1.5 s plus margin', 1.5 <= len(utts[0])/d.RATE <= 2.4, len(utts[0])/d.RATE)
    check('second phrase about 2 s plus margin', 2.0 <= len(utts[1])/d.RATE <= 2.9, len(utts[1])/d.RATE)

# noisy room: constant hiss should not count as speech forever
hiss = noise(6.0, 0.02)
ep2 = d.Endpointer(); got = []
for i in range(0, len(hiss) - d.BLOCK, d.BLOCK):
    got += ep2.feed(hiss[i:i+d.BLOCK])
check('steady hiss does not make endless speech', not ep2.in_speech or len(ep2.buf) < 400, len(ep2.buf))

# long speech is cut at the limit
long = voice(30.0)
ep3 = d.Endpointer(); got = []
for i in range(0, len(long) - d.BLOCK, d.BLOCK):
    got += ep3.feed(long[i:i+d.BLOCK])
check('very long speech is cut into pieces', len(got) >= 1 and all(len(g)/d.RATE <= 26 for g in got), [len(g)/d.RATE for g in got])

# --- commands
check('new paragraph', d.parse_command('New paragraph.') == ('newline', 2))
check('new line', d.parse_command('new line') == ('newline', 1))
check('polish command', d.parse_command('Polish that.') == ('polish', 0) and d.parse_command('polish the silver') is None)
check('stop', d.parse_command('Stop dictation.') == ('stop', 0))
check('ordinary text is not a command', d.parse_command('I need a new paragraph in the post.') is None)


# --- spoken deleting (worded like the Voice In extension)
check('delete that', d.parse_command('Delete that.') == ('delete_that', 0) and d.parse_command('Scratch that') == ('delete_that', 0))
check('delete everything', d.parse_command('Delete everything.') == ('delete_all', 0) and d.parse_command('clear all') == ('delete_all', 0))
check('delete word and delete last word', d.parse_command('Delete word.') == ('delete_words', 1) and d.parse_command('delete last word') == ('delete_words', 1))
check('delete last N words', d.parse_command('Delete the last three words.') == ('delete_words', 3) and d.parse_command('delete last 12 words') == ('delete_words', 12))
check('select all and undo', d.parse_command('Select all.') == ('select_all', 0) and d.parse_command('Undo.') == ('undo', 0))
check('deleting inside a sentence is not a command',
      d.parse_command('please delete the last word of the report') is None and d.parse_command('I will delete that file') is None)
o = d.Output()
for s in ("The meeting went well", " and we agreed", " to start in March."):
    o.remember(s)
check('delete that removes the last phrase', o.pop_phrase() == 19 and o.tail == "The meeting went well and we agreed", o.tail)
check('delete two words counts the space before each', o.pop_words(2) == 10 and o.tail == "The meeting went well and", o.tail)
check('delete one word counts the space before it', o.pop_words(1) == 4 and o.tail == "The meeting went well", o.tail)
check('after deleting words, delete that has nothing to remove', o.pop_phrase() == 0)
o2 = d.Output(); o2.remember("one two")
check('more words than there are removes only what exists', o2.pop_words(5) == 7 and o2.tail == "", o2.tail)

# --- output spacing and capitals
o = d.Output(["Samarkand"])          # no sentence check (boundary=None): nothing is added at a pause
check('first phrase: no leading space, no stop added', o.prepare('Hello there.') == 'Hello there')
check('next phrase gets a space and a small letter', o.prepare('How are you?') == ' how are you')
o.reset(); o.prepare('I went to the shop and')
check('capital after a pause is lowered', o.prepare('The prices were high.') == ' the prices were high')
o.reset(); o.prepare('I went to see')
check('names from the vocabulary keep their capital', o.prepare('Samarkand for a week.') == ' Samarkand for a week')
o.reset(); o.prepare('And then')
check('I stays capital', o.prepare("I'm not sure.") == " I'm not sure")
o.reset(); o.prepare('First line.'); o.newline(1)
check('no space after a new line', o.prepare('Second line.') == 'Second line')
o.reset()
check('spoken full stop', o.prepare('That is all full stop') == 'That is all.')
check('after a spoken full stop the next phrase keeps its capital', o.prepare('Next thing') == ' Next thing')
check('spoken comma and question mark', d.Output().prepare('well comma is it question mark') == 'well, is it?')
check('ellipsis from Whisper is dropped', d.Output().prepare('...check the difference...') == 'check the difference')
check('a cough is dropped', d.Output().prepare('Ahem.') == '' and d.Output().prepare('[coughs]') == '')
# with a sentence check that says "new sentence here": full stop and a capital
o2 = d.Output([], False, lambda prev, new: '.')
o2.prepare('it looks fine')
check('sentence check adds a full stop and a capital', o2.prepare('I think so') == '. I think so')
check('hallucination dropped', d.Output().prepare('Thank you.') == '')

# --- vocabulary and prompt
import tempfile, os
p = os.path.join(tempfile.mkdtemp(), 'v.txt')
open(p, 'w').write('; comment\nCodex\nChrome\nKodak\'s => Codex\ncrime => Chrome\n\nSamarkand\n')
names = d.load_vocab(p)
check('vocabulary keeps meant words once', names == ['Codex', 'Chrome', 'Samarkand'], names)
pr = d.build_prompt(names, 'We went to Samarkand.')
check('prompt carries names and omits previous text', 'Codex' in pr and 'We went to Samarkand.' not in pr)
for said in ('Delete it all.', 'delete all the text', 'Deleted all', 'delete the lot', 'Delete everything'):
    check('%r deletes everything' % said, d.parse_command(said) == ('delete_all', 0), d.parse_command(said))
check('delete lost word (misheard last) still deletes one word', d.parse_command('Delete lost word.') == ('delete_words', 1), d.parse_command('Delete lost word.'))
check('delete lost three words', d.parse_command('delete lost three words') == ('delete_words', 3))
# --- commands that are misheard (delete last N words, paste that, press enter)
for said, want in (('Deleted lost free word.', ('delete_words', 3)), ('delete the last three words', ('delete_words', 3)),
                   ('Delete last tree words', ('delete_words', 3)), ('delete lest three words', ('delete_words', 3)),
                   ('delete last for words', ('delete_words', 4)), ('Delete, last, 2 words.', ('delete_words', 2)),
                   ('deleting the past two worlds', ('delete_words', 2)), ('delete list word', ('delete_words', 1)),
                   ('de lete last three words', ('delete_words', 3)), ('Delete last five word please', ('delete_words', 5)),
                   ('remove the last ten words', ('delete_words', 10)), ('Pace that.', ('paste', 0)), ('Pasted it', ('paste', 0)),
                   ('Taste that', ('paste', 0)), ('Press center.', ('enter', 0)), ('Pres inter', ('enter', 0)),
                   ('dress enter', ('enter', 0)), ('Press, enter.', ('enter', 0))):
    check('%r is understood as %r' % (said, want), d.parse_command(said) == want, d.parse_command(said))
for said in ('I will delete the last of the boxes tomorrow', 'please delete the file called notes', 'the last three words were wrong',
             'we should paste the results into the report later', 'press the button to enter', 'I went past that', 'he said delete',
             'delete it', 'enter the building', 'delete a', 'delete 0', 'delete 11', 'I will delete 3 files tomorrow'):
    check('ordinary speech %r is not a command' % said, d.parse_command(said) is None, d.parse_command(said))
# --- short form: "delete N" (1 to 10)
for said, want in (('Delete 1.', ('delete_words', 1)), ('delete 3', ('delete_words', 3)), ('delete 10', ('delete_words', 10)),
                   ('delete one', ('delete_words', 1)), ('delete five', ('delete_words', 5)), ('delete ten', ('delete_words', 10)),
                   ('erase 2', ('delete_words', 2)), ('remove four', ('delete_words', 4)), ('Deleted 3.', ('delete_words', 3)),
                   ('delete free', ('delete_words', 3)), ('delete to', ('delete_words', 2)), ('delete for', ('delete_words', 4)),
                   ('delete 5 please', ('delete_words', 5))):
    check('short delete %r is understood as %r' % (said, want), d.parse_command(said) == want, d.parse_command(said))
# --- typing by pasting into remote windows
check('paste keys parsed', d.parse_keys('ctrl+v') == [0x11, 0x56] and d.parse_keys('Ctrl + Shift + V') == [0x11, 0x10, 0x56] and d.parse_keys('win+v') == [0x5B, 0x56])
check('right-hand keys are named', d.parse_keys('rctrl+v') == [0x11D, 0x56] and d.parse_keys('Right Alt + v') == [0x138, 0x56])
check('bad paste keys fall back to ctrl+v', d.parse_keys('banana') == [0x11, 0x56] and d.parse_keys('') == [0x11, 0x56])
pw = 'chrome remote desktop, remote desktop connection,mac mini'
check('a remote window is recognised', d.wants_paste('Mac mini - Chrome Remote Desktop', pw) and d.wants_paste('server - Remote Desktop Connection', pw) and d.wants_paste('MAC MINI', pw))
check('an ordinary window is not', not d.wants_paste('Untitled - Notepad', pw) and not d.wants_paste('', pw) and not d.wants_paste('anything', ''))
# --- spoken full stop and question mark, including the ways they are misheard
def spoke(t):
    return d.Output().prepare(t)
for said in ('we went home full stop', 'we went home full stops', 'we went home. Full stuff.', 'we went home full stock',
             'we went home full-stop', 'we went home fullstop', 'we went home, full step.', 'we went home Full stup'):
    check('%r gives a full stop' % said, spoke(said) == 'we went home.', spoke(said))
for said in ('is it ready question mark', 'is it ready question marks', 'is it ready question mart', 'is it ready question mock.',
             'is it ready question-mark', 'is it ready? Question mark?', 'is it ready questionmark', 'is it ready question marc'):
    check('%r gives a question mark' % said, spoke(said) == 'is it ready?', spoke(said))
for said in ('is it ready costume mark', 'is it ready costume marks.', 'is it ready christian mark', 'is it ready cushion mark', 'is it ready quest mark'):
    check('%r gives a question mark' % said, spoke(said) == 'is it ready?', spoke(said))
for said in ('we went home fool stop', 'we went home fall stop', 'we went home foul stop'):
    check('%r gives a full stop' % said, spoke(said) == 'we went home.', spoke(said))
check('a trade mark is left alone', spoke('they registered the trade mark') == 'they registered the trade mark', spoke('they registered the trade mark'))
check('full stack is left alone', spoke('he is a full stack developer') == 'he is a full stack developer', spoke('he is a full stack developer'))
check('full steam is left alone', spoke('we sailed at full steam ahead') == 'we sailed at full steam ahead', spoke('we sailed at full steam ahead'))
check('a question about the marks is left alone', spoke('the question was about the marks') == 'the question was about the marks', spoke('the question was about the marks'))
check('full stop then more words', spoke('we went home full stop then we ate') == 'we went home. Then we ate', spoke('we went home full stop then we ate'))
# --- personal dictionary (made-up words only)
txt = ('zorbo,Zorbax\nzorbo two,Zorbax Two\nzorbax,Zorbax\nholla,Hola\nright,right\ncaps,<capitalize>\n'
       'comma word,","\ncolon,:\ndash,-\ndot zed,.zed\nsn,"a snippet, with a comma"\nsink,"sync\n"\nmiss spelt.,Misspelt\n')
dd = d.parse_dictionary(txt)
check('dictionary reads quoted commas and lines', dd['comma word'] == ',' and dd['sn'] == 'a snippet, with a comma', dd)
check('dictionary keys ignore capitals and a trailing full stop', 'miss spelt' in dd and dd['sink'].strip() == 'sync')
act = d.active_entries(dd)
check('commands and do-nothing entries are not applied', 'caps' not in act and 'right' not in act and 'zorbo' in act)
cd = d.compile_dictionary(dd)
ap = lambda t: d.apply_dictionary(cd, t)
check('replaces a word, any capitals', ap('I met Zorbo today') == 'I met Zorbax today', ap('I met Zorbo today'))
check('longest phrase wins', ap('zorbo two arrived') == 'Zorbax Two arrived', ap('zorbo two arrived'))
check('keeps Whisper stop after a word', ap('Hello, zorbo.') == 'Hello, Zorbax.', ap('Hello, zorbo.'))
check('whole words only', ap('zorbos and azorbo') == 'zorbos and azorbo', ap('zorbos and azorbo'))
check('a spoken comma sits against the word', ap('one comma word two') == 'one, two', ap('one comma word two'))
check('a spoken colon takes its own stop', ap('note colon. next') == 'note: next', ap('note colon. next'))
check('dash joins the words', ap('well dash known') == 'well-known', ap('well dash known'))
check('suffix sits against the word', ap('site dot zed') == 'site.zed', ap('site dot zed'))
dd2 = d.parse_dictionary('pe,Plain English.\nzorbo,Zorbax\n'); cd2 = d.compile_dictionary(dd2)
for said in ('PE', 'PE.', 'P.E.', 'P E', 'p-e'):
    check('abbreviation heard as %r expands once, with one stop' % said, d.apply_dictionary(cd2, said) == 'Plain English.', d.apply_dictionary(cd2, said))
check('a number stuck to the abbreviation is kept', d.apply_dictionary(cd2, 'explain in 3PE') == 'explain in 3 Plain English.' and d.apply_dictionary(cd2, 'in 2PE.') == 'in 2 Plain English.', d.apply_dictionary(cd2, 'in 2PE.'))
check('a number alone is left alone', d.apply_dictionary(cd2, 'there are 3 of them') == 'there are 3 of them')
check('abbreviation does not touch real words', d.apply_dictionary(cd2, 'pet people') == 'pet people')
check('snippet expands', ap('sn') == 'a snippet, with a comma', ap('sn'))
check('no dictionary leaves text alone', d.apply_dictionary(None, 'zorbo') == 'zorbo')
o3 = d.Output([]); o3.set_dictionary(dd, ['Zorbax'])
check('replacement in the middle of a phrase keeps its capital', o3.prepare('I met zorbo today') == 'I met Zorbax today')
nm = d.dictionary_names(dd)
check('names for Whisper are short targets only', 'Zorbax' in nm and 'a snippet, with a comma' not in nm and '<capitalize>' not in nm, nm)
# merge: a change on one side travels, a deletion travels, a clash goes to the newer copy
base = {'a': '1', 'b': '2', 'c': '3'}
m = d.merge_three(base, {'a': '1', 'b': '2', 'c': '3', 'x': 'L'}, {'a': '1', 'c': '3', 'y': 'S'})
check('merge keeps both additions and the deletion', m == {'a': '1', 'c': '3', 'x': 'L', 'y': 'S'}, m)
check('merge clash: newer copy wins', d.merge_three({'a': '1'}, {'a': 'L'}, {'a': 'S'}, True)['a'] == 'S' and d.merge_three({'a': '1'}, {'a': 'L'}, {'a': 'S'}, False)['a'] == 'L')
# sync two folders end to end
tmp = tempfile.mkdtemp(); loc = os.path.join(tmp, 'pc1', 'dictionary.csv'); loc2 = os.path.join(tmp, 'pc2', 'dictionary.csv')
sh = os.path.join(tmp, 'drive', 'dictionary.csv'); os.makedirs(os.path.dirname(sh))
b1 = os.path.join(tmp, 'pc1', 'base'); b2 = os.path.join(tmp, 'pc2', 'base')
d.write_dictionary(loc, {'zorbo': 'Zorbax'})
check('first PC sync', d.sync_dictionary(loc, sh, b1) == 'synced' and d.read_dictionary(sh) == {'zorbo': 'Zorbax'})
check('second PC receives it', d.sync_dictionary(loc2, sh, b2) == 'synced' and d.read_dictionary(loc2) == {'zorbo': 'Zorbax'})
d.write_dictionary(loc2, {'zorbo': 'Zorbax', 'holla': 'Hola'}); d.sync_dictionary(loc2, sh, b2); d.sync_dictionary(loc, sh, b1)
check('a word added on PC 2 reaches PC 1', d.read_dictionary(loc) == {'zorbo': 'Zorbax', 'holla': 'Hola'}, d.read_dictionary(loc))
d.write_dictionary(loc, {'holla': 'Hola'}); d.sync_dictionary(loc, sh, b1); d.sync_dictionary(loc2, sh, b2)
check('a deletion on PC 1 reaches PC 2', d.read_dictionary(loc2) == {'holla': 'Hola'}, d.read_dictionary(loc2))
check('missing shared folder is reported, not fatal', d.sync_dictionary(loc, os.path.join(tmp, 'nodrive', 'dictionary.csv'), b1) == 'unavailable')
# --- Voice In style commands: caps, caps on/off, delete line/sentence, backspace N, redo
cmds = {'caps': '<capitalize>', 'caps on': '<case:upper>', 'caps off': '<case:default>', 'sentence case': '<case:sentence>', 'send message': '<enter>', 'zorbo': 'Zorbax'}
ce = d.command_entries(cmds)
check('command entries found, <enter> deliberately left out', ce == {'caps': ('caps', 0), 'caps on': ('case', 'upper'), 'caps off': ('case', 'default'), 'sentence case': ('case', 'sentence')}, ce)
check('caps phrase is a command', d.parse_command('Caps.', ce) == ('caps', 0) and d.parse_command('caps on', ce) == ('case', 'upper'))
check('send message is not Enter', d.parse_command('send message', ce) is None)
check('commands only match the whole phrase', d.parse_command('the caps are on the table', ce) is None)
check('delete line / redo', d.parse_command('delete line') == ('delete_line', 0) and d.parse_command('Redo that.') == ('redo', 0))
check('delete sentence', d.parse_command('Delete sentence.') == ('delete_sentence', 0) and d.parse_command('delete the last sentence') == ('delete_sentence', 0))
check('backspace with a number of characters', d.parse_command('backspace') == ('backspace', 1) and d.parse_command('Backspace 5.') == ('backspace', 5)
      and d.parse_command('backspace twenty characters') == ('backspace', 20) and d.parse_command('back space 40') == ('backspace', 40) and d.parse_command('backspace 500') is None)
oc = d.Output([]); oc.set_dictionary(cmds, [])
oc.last = 'we met'; oc.cap_next = True
check('caps capitalises the next word', oc.prepare('london today') == ' London today')
check('caps only lasts one phrase', oc.prepare('and paris') == ' and paris')
oc.last = 'we met'
check('caps in front of words in one phrase', oc.prepare('Caps london today') == ' London today')
oc.case_mode = 'upper'
check('caps on gives capitals', oc.prepare('hello there') == ' HELLO THERE')
oc.case_mode = 'default'
check('caps off gives normal text', oc.prepare('hello there') == ' hello there')
os_ = d.Output([]); os_.remember(' First one.'); os_.remember(' Second one.')
n_ = os_.pop_sentence()
check('delete sentence removes only the last sentence', n_ == len(' Second one.') and os_.tail == ' First one.', (n_, os_.tail))
os_.tail = ' Only one here?'
check('delete sentence on a single sentence', os_.pop_sentence() == len(' Only one here?') and os_.tail == '')
os_.tail = ' Line one.' + chr(10) + 'Second line text'
check('delete sentence stops at a new line', os_.pop_sentence() == len('Second line text') and os_.tail == ' Line one.' + chr(10), repr(os_.tail))
check('screenshot commands', all(d.parse_command(x) == ('screenshot', 0) for x in ('Screenshot.', 'Take a screenshot', 'snipping tool', 'Print screen.')) and d.parse_command('I took a screenshot yesterday') is None)
check('cut and copy commands', d.parse_command('Cut that.') == ('cut', 0) and d.parse_command('copy') == ('copy', 0) and d.parse_command('Select all.') == ('select_all', 0) and d.parse_command('copy the file to the server') is None and d.parse_command('please cut the budget') is None)
oc2 = d.Output([]); oc2.set_dictionary(cmds, [])
oc2.last = 'we said'
check('caps in the middle of a phrase', oc2.prepare('hello caps goodbye') == ' hello Goodbye', oc2.prepare('hello caps goodbye'))
oc2.last = 'we said'
check('all caps in the middle of a phrase', oc2.prepare('hello all caps goodbye now') == ' hello GOODBYE now')
oc2.last = 'we said'
check('caps at the end applies to the next phrase', oc2.prepare('hello caps') == ' hello' and oc2.prepare('goodbye') == ' Goodbye')
check('all caps alone is a command', d.parse_command('All caps.') == ('allcaps', 0))
oc3 = d.Output([]); oc3.set_dictionary(cmds, [])
oc3.last = 'we said'
check('all cats is heard as all caps in a short phrase', oc3.prepare('hello all cats goodbye') == ' hello GOODBYE')
oc3.last = 'we said'
check('all cabs and all cap too', oc3.prepare('hello all cabs goodbye') == ' hello GOODBYE' and d.Output([]).prepare('all cap yes') == 'YES')
oc3.last = 'we said'
check('a real sentence about cats is left alone', oc3.prepare('I think all cats like fish very much') == ' I think all cats like fish very much')
check('all cats alone is the command', d.parse_command('All cats.') == ('allcaps', 0))
print(ok, 'passed,', bad, 'failed')
