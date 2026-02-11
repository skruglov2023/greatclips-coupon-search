I got tired of clicking EVERY SINGLE LINK to find out if they work for my area. 
So, with a little help and some personal modifications, I have this wonder. 
Once you install all of the packages for it, simply `python main.py`. It'll check the site for all of the links, then save all of the links alongside their valid location(s) and the date it found the link on.
On subsequent runs, it will skip links it's already seen. All you do then is `grep [state/location] results.csv`, followed by `grep participating results.csv`. This covers both formats that appear most frequently on the site. 
Now all that's left to do is to check it once a month or whenever you need a haircut. 
